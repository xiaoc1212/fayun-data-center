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
import { dayAgo, fmtNum, md, mdhm, nowStr, validateDateRange, whenText } from '../core/format';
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

const BASES: Array<[string, string]> = [
  ['shandong', '山东基地'],
  ['shangyu', '上虞基地'],
  ['wuhu', '芜湖基地'],
];
const LOGI_STATUS = ['已派车', '已到位', '已装车', '在途', '已到达', '场外排队', '卸货中', '已卸货', '已离场'];
const AMOUNTS = ['全部实装', '部分实装', '暂用开单'];
const RULE_COL: Record<string, string> = { 'hg-trip': 'plate', 'hg-real': 'basis' };

function differs(a?: number | null, b?: number | null): boolean {
  return a != null && b != null && Math.abs(Number(a) - Number(b)) > 0.005;
}

function readStoredRulesOpen(): boolean {
  try {
    return localStorage.getItem('console.rules.v3.hengan') !== 'false';
  } catch {
    return true;
  }
}

export const HenganPage: React.FC = () => {
  const {
    overview,
    overviewErr,
    henganState,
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
    queryHengan,
    exportPlatform,
    openConfirm,
    openLocalPath,
    cancelJobs,
    triggerLogin,
    go,
  } = useAppStore();

  const [srcChecked, setSrcChecked] = useState<Record<string, boolean>>({
    shandong: true,
    shangyu: true,
    wuhu: true,
  });
  const [rulesOpen, setRulesOpen] = useState<boolean>(readStoredRulesOpen);
  const [picked, setPicked] = useState<PickedFacets>({});
  const [queryText, setQueryText] = useState('');
  const [page, setPage] = useState(1);
  const [fold, setFold] = useState<FoldState>({ one: {}, all: null });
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

  const allUnits = useMemo(() => overview?.units?.hengan || [], [overview]);
  const clockFull = overview?.now || nowStr();
  const clockHm = clockFull.slice(11, 16);
  const clockDay = clockFull.slice(0, 10);

  const policyParam = (id: string, key: string, fallback: string) => {
    const r = (policy?.rules || []).find((x) => x.id === id);
    return String(r?.params?.[key] || fallback);
  };
  const gate = policyParam('hg-gate', 'gate', '14:00');
  const cutoff = policyParam('hg-late', 'cutoff', '22:00');
  const lastPush = useMemo(() => {
    const t = henganState?.config?.dailyPush?.times;
    return t && t.length ? t[t.length - 1] : cutoff;
  }, [cutoff, henganState]);

  const selectedBases = useMemo(() => BASES.filter((b) => srcChecked[b[0]]).map((b) => b[0]), [srcChecked]);

  const filterGroups: FacetGroupDef[] = useMemo(() => {
    const rs = config?.wecom?.routes || [];
    const gOpts: string[] = [];
    const push = (g?: string) => {
      const s = String(g || '').trim();
      if (s && !gOpts.includes(s)) gOpts.push(s);
    };
    rs.filter((r) => {
      const p = String(r.platform || '').trim();
      return !p || p === '*' || p === 'hengan';
    }).forEach((r) => push(r.groupName));
    allUnits.forEach((u) => push(u.group?.name));
    if (!gOpts.length) gOpts.push('恒安群');
    const oneGroup = gOpts.length <= 1;

    return [
      {
        key: 'code',
        line: 1,
        label: '能不能发',
        options: ['可发', `等 ${gate}`, '等发车', `等 ${cutoff}`, '当日不发', '结果不明', '已发送'],
        values: (u) => [u.label],
      },
      {
        key: 'note',
        line: 1,
        label: '需要留意',
        alert: true,
        hideZero: true,
        options: [TAGS.manual, TAGS.partial, TAGS.edited],
        values: (u) => tagsOf(u, !!drafts[u.id]),
      },
      {
        key: 'base',
        line: 2,
        label: '发货地',
        options: BASES.map((b) => b[1]),
        values: (u) => [String(u.site || '').trim() || '未知基地'],
      },
      {
        key: 'group',
        line: 3,
        label: '目标群',
        options: gOpts,
        fixed: oneGroup,
        fixedTip: oneGroup ? '在「分群与模拟」中调整' : '',
        values: (u) => [u.group?.name || '恒安群'],
      },
      {
        key: 'logi',
        line: 3,
        label: '平台状态',
        hideZero: true,
        options: LOGI_STATUS,
        values: (u) => u.statuses,
      },
      {
        key: 'basis',
        line: 3,
        label: '数量依据',
        hideZero: true,
        options: AMOUNTS,
        values: (u) => (u.amount ? [u.amount] : []),
      },
    ];
  }, [allUnits, config?.wecom?.routes, cutoff, drafts, gate]);

  const visibleList = useMemo(
    () => filterUnits(allUnits, filterGroups, picked, queryText),
    [allUnits, filterGroups, picked, queryText],
  );
  const facets = useMemo(
    () => computeFacets(allUnits, filterGroups, picked, queryText),
    [allUnits, filterGroups, picked, queryText],
  );

  const shownMap = useMemo(() => {
    const m: Record<string, boolean> = {};
    visibleList.forEach((u) => {
      m[u.id] = true;
    });
    return m;
  }, [visibleList]);

  const bag = useMemo(() => computeBag(allUnits, sel, shownMap, moved), [allUnits, moved, sel, shownMap]);

  const pgInfo = useMemo(() => {
    const total = visibleList.length;
    if (!pageSize || pageSize <= 0) {
      return { rows: visibleList, total, page: 1, pages: 1, start: total ? 1 : 0, end: total };
    }
    const pages = Math.max(1, Math.ceil(total / pageSize));
    const cur = Math.max(1, Math.min(pages, page));
    const s = (cur - 1) * pageSize;
    const e = Math.min(total, s + pageSize);
    return { rows: visibleList.slice(s, e), total, page: cur, pages, start: total ? s + 1 : 0, end: e };
  }, [page, pageSize, visibleList]);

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
        if (idx >= 0 && pageSize > 0) setPage(Math.floor(idx / pageSize) + 1);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [openId, pageSize, setAutoOpened, setOpenId, visibleList]);

  const ruleCards = useMemo(
    () => (policy?.rules || []).filter((x) => x.page === 'hengan' && x.card),
    [policy?.rules],
  );

  const colConfig: DispatchTableColumnConfig = useMemo(() => {
    const no: Record<string, number> = {};
    ruleCards.forEach((x, i) => {
      if (RULE_COL[x.id]) no[RULE_COL[x.id]] = i + 1;
    });
    const renderAmount = (text?: string) => (
      <MiniBadge text={text} variant={text === AMOUNTS[0] ? 'ok' : text === AMOUNTS[1] ? 'warn' : ''} />
    );
    return {
      rule: no,
      name: { basis: '数量依据', qty: '件', no: '派车单号' },
      cap: { time: '实际离场时间', basis: '实装/开单', from: '目标群', to: '送货客户 · 详细地址' },
      cells: (u: DispatchUnit) => {
        const dest = u.destination || '-';
        const one = !dest.includes('、') ? dest.replace(/ [\d.]+$/, '') : dest;
        return {
          time: u.time ? (
            mdhm(u.time)
          ) : (
            <>
              <div>未发车</div>
              <div className="s">计划 {md(u.planned)}</div>
            </>
          ),
          plate: <span className="pl key">{u.plate}</span>,
          basis: renderAmount(u.amount),
          driver: (
            <>
              <div>{u.driver || '司机待定'}</div>
              {u.phone ? <div className="s">{u.phone}</div> : null}
            </>
          ),
          to: (
            <>
              <div>
                <span className="el" title={one}>
                  {one}
                </span>
              </div>
              <div className="s">
                <span className="el" title={u.address || (u.warehouses || []).join('、')}>
                  {u.address || (u.warehouses || []).join('、')}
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
        };
      },
      sub: (d: UnitLine) => {
        const real = d.realVolume != null;
        return {
          time: d.time ? mdhm(d.time) : '未发车',
          basis: <span className="s">{real ? '实装' : '开单'}</span>,
          qty: fmtNum(d.realQty != null ? d.realQty : d.qty, 0),
          volume: fmtNum(real ? d.realVolume : d.volume, 4),
        };
      },
    };
  }, [ruleCards]);

  if (loading && !henganState) {
    return (
      <div style={{ padding: '72px 0', textAlign: 'center' }}>
        <Spin size="large" tip="正在读取恒安发运数据…" />
      </div>
    );
  }

  const curRange = range.hengan;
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
  const fetchErr = rangeErr || (selectedBases.length ? '' : '请先勾选要更新的基地。');
  const pickedNames = BASES.filter((b) => selectedBases.includes(b[0])).map((b) => b[1]);
  const fetchLabel = `获取恒安（${
    pickedNames.length === 1
      ? `仅${pickedNames[0]}`
      : pickedNames.length === BASES.length
        ? '三个基地'
        : pickedNames.join('+') || '未选基地'
  }）`;
  const fetchNote =
    selectedBases.length && selectedBases.length < BASES.length
      ? '没勾的基地保留上次结果'
      : '每个基地各取各的，互不影响';

  const sourceInfo = (key: string) => {
    const hit = (henganState?.scopeResults || []).find((x) => x.key === key);
    const us = allUnits.filter((u) => u.base === key);
    if (henganState?.empty || !hit) return { text: '尚未获取' };
    if (!hit.ok) return { text: '上次获取失败', warn: true };
    const upd = hit.updatedAt || '';
    const old =
      us.some((u) => u.refetch) ||
      (upd.slice(0, 10) === clockDay && upd.slice(0, 16) < `${clockDay} ${gate}` && clockFull.slice(0, 16) >= `${clockDay} ${gate}`);
    return {
      warn: old,
      text: `${mdhm(upd)} · ${us.length} 趟${old ? `，已过 ${gate} 请重取` : ''}`,
    };
  };

  const hgAccounts = accounts.filter((a) => a.platform === 'hengan');
  const needLoginAccs = hgAccounts.filter((a) => a.status === 'expired' || a.status === 'nologin');
  const baseErrors = (overview?.platformMeta?.hengan?.errors || []).filter(
    (e) => !needLoginAccs.some((a) => (`恒安${e}`).startsWith(`恒安${a.name}`)),
  );

  const jumpFilter = (groupKey: string, values: string[]) => {
    setPicked({ [groupKey]: values });
    setQueryText('');
    setPage(1);
  };

  const tlLink = (groupKey: string, values: string[], pred: (u: DispatchUnit) => boolean, label: string) => {
    const n = allUnits.filter(pred).length;
    if (!n) return null;
    return (
      <>
        {' '}
        <button type="button" className="rule-link" onClick={() => jumpFilter(groupKey, values)}>
          {label} {n} 趟
        </button>
      </>
    );
  };

  const liveRange = curRange.from <= clockDay && curRange.to >= clockDay;
  const lateUnits = allUnits.filter((u) => !!u.manual);
  const allUnfolded = fold.all === true;
  const usableCount = bag.usable.length;
  const exportTargets = usableCount ? bag.usable : visibleList.filter((u) => u.canExport);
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

  return (
    <div className="bd hengan">
      <header className="head">
        <div className="ttl">
          <h1>恒安 · 恒快发</h1>
          <span className="s">{whenText(overview?.platformMeta?.hengan)}</span>
        </div>
        <div className="row">
          <Button
            size="small"
            icon={<LinkOutlined />}
            href="https://hkf.hengan.com/hadc-tenant/transport/dispatch/"
            target="_blank"
            rel="noopener noreferrer"
          >
            打开平台网站
          </Button>
          <Button
            size="small"
            icon={<FolderOpenOutlined />}
            onClick={() => openLocalPath(records?.exportDirs?.hengan || '', true)}
          >
            打开导出目录
          </Button>
        </div>
      </header>

      {/* 获取数据（极简单行：日期 + 基地勾选 + 获取按钮，时间明细按需展开） */}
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
              if (Number.isFinite(d)) setDateRange('hengan', dayAgo(d), today);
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
                setDateRange('hengan', vals[0].format('YYYY-MM-DD'), vals[1].format('YYYY-MM-DD'));
              }
            }}
          />
          <span className="f-sep" aria-hidden="true" />
          <div className="src-inline" role="group" aria-label="本次联网更新基地">
            <span className="src-lbl">基地</span>
            {BASES.map(([k, name]) => {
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
              title="各基地最近更新时间"
              content={
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {BASES.map(([k, name]) => {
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
                onClick={() => queryHengan(selectedBases, BASES.length)}
              >
                {busy.query ? '获取中…' : fetchLabel}
              </Button>
            </Tooltip>
            {busy.query ? (
              <Button danger type="primary" size="middle" icon={<StopOutlined />} onClick={() => cancelJobs('hengan')}>
                中止
              </Button>
            ) : null}
          </div>
        </div>

        {fetchErr ? <div className="warn-t">{fetchErr}</div> : null}
        {!fetchErr && dirtyRange.hengan && !busy.query ? (
          <div className="warn-t">条件已修改，下面还是上次的结果。点「{fetchLabel}」更新。</div>
        ) : null}
      </section>

      {needLoginAccs.length ? (
        <Alert
          type="warning"
          showIcon
          message={
            <span>
              <b>{needLoginAccs.map((a) => `恒安${a.name}`).join('、')}需要登录。</b> 登录后可联网更新数据。
            </span>
          }
          action={
            needLoginAccs.length === 1 ? (
              <Button
                size="small"
                disabled={needLoginAccs[0].loginState === 'waiting'}
                onClick={() => triggerLogin('hengan', needLoginAccs[0].key)}
              >
                {needLoginAccs[0].loginState === 'waiting'
                  ? '等你在弹出的窗口里登录'
                  : `登录恒安${needLoginAccs[0].name}`}
              </Button>
            ) : (
              <Button size="small" onClick={() => go('accounts')}>
                去登录
              </Button>
            )
          }
        />
      ) : null}

      {baseErrors.length ? (
        <Alert
          type="warning"
          showIcon
          message={
            <span>
              <b>上次获取有账号未成功：</b>
              {baseErrors.map((e) => `恒安${e}`).join('；')}。重新获取后更新。
            </span>
          }
        />
      ) : null}

      {overviewErr ? <Alert type="error" showIcon message={`群发记录读取失败，暂不能预览。${overviewErr}`} /> : null}

      {/* 本平台规则（默认单行时间带 + 规则大字标题竖线分隔，点击展开第二行详细说明） */}
      {rulesOpen ? (
        <section className="band rules">
          <div className="rh">
            <h2 className="rules-title">
              本平台规则
              <span className="rules-scope-tag">恒快发 · 每日两次固定推送</span>
            </h2>
            <button
              type="button"
              className="rules-toggle"
              aria-expanded={true}
              onClick={() => {
                setRulesOpen(false);
                try {
                  localStorage.setItem('console.rules.v3.hengan', 'false');
                } catch {
                  // ignore
                }
              }}
            >
              收起说明 <UpOutlined />
            </button>
          </div>
          <div className="tl">
            <div className={liveRange && clockHm < gate ? 'now' : ''} aria-current={liveRange && clockHm < gate ? 'time' : undefined}>
              <b>
                {gate} 前{liveRange && clockHm < gate ? <small>现在 {clockHm}</small> : null}
              </b>
              <span>
                全部等待，等当天加单完成。
                {tlLink('code', [`等 ${gate}`], (u) => u.code === 'before14', '等待')}
              </span>
            </div>
            <div
              className={liveRange && clockHm >= gate && clockHm < cutoff ? 'now' : ''}
              aria-current={liveRange && clockHm >= gate && clockHm < cutoff ? 'time' : undefined}
            >
              <b>
                {gate} – {cutoff}
                {liveRange && clockHm >= gate && clockHm < cutoff ? <small>现在 {clockHm}</small> : null}
              </b>
              <span>
                有实际发车时间才能发。
                {tlLink('code', ['可发'], (u) => u.code === 'ready', '可发')}
                {tlLink('code', ['等发车', `等 ${cutoff}`], (u) => u.code === 'departure' || u.code === 'wait22', '等发车')}
              </span>
            </div>
            <div>
              <b>{cutoff} 补查</b>
              <span>
                已发车的补发；仍无司机且未发车，当日不发。
                {tlLink('code', ['当日不发'], (u) => u.code === 'expired', '不发')}
              </span>
            </div>
            <div className={liveRange && clockHm >= cutoff ? 'now' : ''} aria-current={liveRange && clockHm >= cutoff ? 'time' : undefined}>
              <b>
                {lastPush} 后才发车{liveRange && clockHm >= cutoff ? <small>现在 {clockHm}</small> : null}
              </b>
              <span>
                {lateUnits.length ? (
                  <b className="bad-t">自动推送不会再发，要人工发。</b>
                ) : (
                  '自动推送不会再发，要人工发。'
                )}
                {tlLink('note', [TAGS.manual], (u) => !!u.manual, '人工处理')}
              </span>
            </div>
          </div>
          {ruleCards.length ? (
            <div className="rb-expanded" style={{ marginTop: 8 }}>
              {ruleCards.map((r, idx) => (
                <div key={r.id} className="rule-col">
                  <div className="rule-col-head">
                    <em className="rule-no">{idx + 1}</em>
                    <span>{r.title}</span>
                  </div>
                  <div className="rule-col-desc" title={r.why}>
                    {r.short}
                  </div>
                </div>
              ))}
            </div>
          ) : null}
        </section>
      ) : (
        <section className="band rules slim">
          <h2 className="rules-title">本平台规则</h2>
          <div className="rule-strip">
            <div className="tl-slim">
              <span className={`tl-slim-item${liveRange && clockHm < gate ? ' now' : ''}`}>
                {gate}前 等待{liveRange && clockHm < gate ? `(${clockHm})` : ''}
                {tlLink('code', [`等 ${gate}`], (u) => u.code === 'before14', '')}
              </span>
              <span className={`tl-slim-item${liveRange && clockHm >= gate && clockHm < cutoff ? ' now' : ''}`}>
                {gate}–{cutoff}
                {liveRange && clockHm >= gate && clockHm < cutoff ? ` 现在${clockHm}` : ''} 已发可发
                {tlLink('code', ['可发'], (u) => u.code === 'ready', '')}
              </span>
              <span className="tl-slim-item">{cutoff} 补查</span>
              <span className={`tl-slim-item${liveRange && clockHm >= cutoff ? ' now' : lateUnits.length ? ' late' : ''}`}>
                {lastPush}后 人工发
                {tlLink('note', [TAGS.manual], (u) => !!u.manual, '')}
              </span>
            </div>
            {ruleCards.map((r, idx) => (
              <span key={r.id} className="rule-item" title={r.short}>
                <em className="rule-no">{idx + 1}</em>
                <b className="rule-name">{r.title}</b>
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
                localStorage.setItem('console.rules.v3.hengan', 'true');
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
            value={queryText}
            onChange={(e) => {
              setQueryText(e.target.value);
              setPage(1);
            }}
            onPaste={(e) => {
              const pasted = e.clipboardData.getData('text/plain');
              if (!/[\r\n]/.test(pasted)) return;
              e.preventDefault();
              setQueryText(pasted.replace(/[\r\n]+/g, ' ').trim());
              setPage(1);
            }}
          />
          <Button
            size="small"
            onClick={() => {
              setPicked({});
              setQueryText('');
              setPage(1);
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
                                setPicked((prev) => toggleFacet(prev, g.key, o.value));
                                setPage(1);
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
                已选 <b>{usableCount}</b> 趟 → <b>{bag.send.length}</b> 条消息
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
          <Button size="small" onClick={() => setFold({ one: {}, all: !allUnfolded })}>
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
              {visibleList.length === allUnits.length ? (
                <>
                  共 <b>{allUnits.length}</b> 趟
                </>
              ) : (
                <>
                  筛出 <b>{visibleList.length}</b> / {allUnits.length} 趟
                </>
              )}
            </span>
            <span>
              <b>{fmtNum(sumField(visibleList, 'qty'), 0)}</b> 件
            </span>
            <span>
              <b>{fmtNum(sumField(visibleList, 'volume'), 4)}</b> 方
            </span>
            <span>
              <b>{fmtNum(sumField(visibleList, 'gross'), 3)}</b> 吨
            </span>
          </span>

          {lastExport.hengan ? (
            <Button type="link" size="small" style={{ paddingInline: 4 }} onClick={() => openLocalPath(lastExport.hengan, false)}>
              打开刚导出的
            </Button>
          ) : null}

          <Button
            className="btn-emerald-outline"
            icon={<ExportOutlined />}
            disabled={!exportTargets.length || !!busy.query || !!busy.exporting}
            loading={!!busy.exporting}
            onClick={() => exportPlatform('hengan', { keys: exportKeys(exportTargets) })}
          >
            {busy.exporting ? '导出中…' : `导出 Excel · ${usableCount ? `已选 ${usableCount}` : `当前 ${exportTargets.length}`}`}
          </Button>

          <Button
            className="btn-emerald-solid"
            icon={<SendOutlined />}
            disabled={!bag.send.length || !!busy.query || !!busy.exporting || !!busy.preview}
            loading={!!busy.preview}
            onClick={() => openConfirm('hengan', bag.send)}
          >
            群发预览 · {bag.send.length} 条
          </Button>
        </div>

        {bag.hidden.length || bag.blocked.length ? (
          <div className="row notes">
            {bag.hidden.length ? (
              <span>
                另有 <b>{bag.hidden.length}</b> 趟已勾但被筛掉，不会导出或发群{' '}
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
                  取消这 {bag.hidden.length} 趟勾选
                </Button>
              </span>
            ) : null}
            {bag.blocked.length ? (
              <span>
                {[
                  blockedWait ? `${blockedWait} 趟要先点开详情确认，才能进群发预览` : '',
                  blockedNever ? `${blockedNever} 趟现在不能发，只能导出` : '',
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
              {henganState?.empty
                ? `选好日期和基地，点「${fetchLabel}」开始。`
                : allUnits.length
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
              onPageChange={setPage}
              onPageSizeChange={(sz) => {
                setPageSize(sz);
                setPage(1);
              }}
              colConfig={colConfig}
              sel={sel}
              moved={moved}
              drafts={drafts}
              openId={openId}
              fold={fold}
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
                setFold((prev) => {
                  const u = visibleList.find((x) => x.id === id);
                  const curOpen =
                    prev.one[id] != null
                      ? prev.one[id]
                      : prev.all != null
                        ? prev.all
                        : !['ready', 'sent', 'repost', 'departed', 'signed'].includes(u?.code || '');
                  return { ...prev, one: { ...prev.one, [id]: !curOpen } };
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
            title={openedUnit.plate || '没有车牌'}
            subtitle={[
              openedUnit.driver || '司机待定',
              openedUnit.site,
              openedUnit.lines.length > 1 ? `${openedUnit.lines.length} 张派车单合成 1 趟` : '',
            ]
              .filter(Boolean)
              .join(' · ')}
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
                <div className="h3">派车单 {openedUnit.lines.length} 张</div>
                <ul className="lines">
                  {openedUnit.lines.map((d, idx) => (
                    <li key={`${d.cp}-${idx}`}>
                      <span className="nw" style={{ fontWeight: 600 }}>
                        {d.cp}
                      </span>
                      <DocStatusBadge text={d.status} />
                      <span className="s">
                        {[
                          d.time ? `${mdhm(d.time)} 发车` : '没有发车时间',
                          d.realVolume != null
                            ? `实装 ${fmtNum(d.realVolume, 4)} 方`
                            : `暂用开单 ${fmtNum(d.volume, 4)} 方`,
                        ].join(' · ')}
                      </span>
                    </li>
                  ))}
                </ul>
                <div className="h3">收货地址</div>
                <p className="s brk" style={{ color: '#334155' }}>
                  {openedUnit.address || '没有'}
                </p>
                <p className="s">{[openedUnit.driver || '司机待定', openedUnit.phone, openedUnit.site].filter(Boolean).join(' · ')}</p>
              </>
            }
          />
        ) : null}
      </div>
    </div>
  );
};
