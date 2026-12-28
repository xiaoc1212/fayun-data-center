/**
 * 与 static/view_model.js 严格同源的纯计算模块（筛选、分面计数、跨分页共享勾选袋、整行点击、子行展开、手改草稿对齐、分群唯一归属与模拟沙盘）。
 * 严禁在此产生副作用或改写业务结论。
 */
import type { DispatchUnit, DraftRecord, RouteRule, SimEntry, SimGroup, SimResult, SitePoolItem } from '../types/api';

export interface TableColSpec {
  key: string;
  name: string;
  cap?: string;
  width: number;
  own?: boolean;
  wide?: boolean;
  num?: boolean;
}

export const COLS: readonly TableColSpec[] = [
  { key: 'pick', name: '', width: 34 },
  { key: 'code', name: '能不能发', cap: '系统判断', width: 94 },
  { key: 'time', name: '发车时间', width: 92 },
  { key: 'status', name: '平台状态', cap: '平台原文', width: 72 },
  { key: 'whole', name: '齐套', cap: '已发车/总单', width: 74 },
  { key: 'plate', name: '车牌', cap: '写进群消息', width: 88 },
  { key: 'basis', name: '', width: 80, own: true },
  { key: 'driver', name: '司机', cap: '电话', width: 92 },
  { key: 'from', name: '发货地', cap: '账号 · 目标群', width: 124 },
  { key: 'account', name: '账号', width: 68, wide: true },
  { key: 'group', name: '目标群', width: 112, wide: true },
  { key: 'to', name: '收货地', width: 0 },
  { key: 'qty', name: '', cap: '合计', width: 56, num: true },
  { key: 'volume', name: '方', cap: '合计', width: 76, num: true },
  { key: 'gross', name: '吨', cap: '合计', width: 54, num: true },
  { key: 'no', name: '', width: 162 },
] as const;

export const TAGS = {
  edited: '消息已手改',
  old: '含已发旧单',
  partial: '部分发车',
  manual: '要人工发',
  transit: '在途车牌不同',
  nomatch: '未匹配仓库',
  plateDiff: '车牌录入不同',
  driverDiff: '司机录入不同',
  suspect: '疑似同车',
} as const;

export function transitDiffers(u: DispatchUnit): boolean {
  return !!(u.transitPlate && u.plate && u.transitPlate !== u.plate);
}

export function tagsOf(u: DispatchUnit, edited: boolean): string[] {
  const out: string[] = [];
  if (u.hasSent) out.push(TAGS.old);
  if (u.manual) out.push(TAGS.manual);
  if (u.partial) out.push(TAGS.partial);
  if (transitDiffers(u)) out.push(TAGS.transit);
  if (u.fallbackName) out.push(TAGS.nomatch);
  if (u.plateDiff) out.push(TAGS.plateDiff);
  if (u.driverDiff) out.push(TAGS.driverDiff);
  if (u.suspect) out.push(TAGS.suspect);
  if (edited) out.push(TAGS.edited);
  return out;
}

export function statusText(x: string): string {
  return x === '30' ? '未发车' : x;
}

export function brief(u: DispatchUnit): string {
  const n = (u.pendingList || []).length;
  switch (u.code) {
    case 'ready':
      return '';
    case 'held':
      return n ? `还差 ${n} 张` : '还有单没发车';
    case 'sent':
      return u.reason || '';
    case 'departed':
      return u.manualDeparted ? '人工确认' : '只可预览';
    case 'before14':
      return u.refetch ? '请重新获取' : '到点后再看';
    default: {
      const map: Record<string, string> = {
        unverified: '等下一轮再查',
        mixed: '先核对再发',
        repost: '发后改过车牌',
        uncertain: '去群里核对',
        stale: '请重新获取',
        corrupt: '记录读不出来',
        pending: '只可导出',
        confirm: '要人工确认',
        unmatched: '请重新获取',
        departure: '还没离场',
        wait22: '无司机未发车',
        expired: '无司机未发车',
        signed: '已签收不补发',
      };
      return map[u.code] || u.reason || '';
    }
  }
}

export function words(text?: string): string[] {
  return String(text || '')
    .toLowerCase()
    .split(/[,，、;；\s]+/)
    .filter(Boolean);
}

export function rawWords(text?: string): string[] {
  return String(text || '')
    .split(/[,，、;；\s]+/)
    .map((x) => x.trim())
    .filter(Boolean);
}

function textOf(u: DispatchUnit): string {
  const parts: Array<string | undefined | string[]> = [
    u.plate,
    u.transitPlate,
    u.fixedPlate,
    u.driver,
    u.phone,
    u.site,
    u.account,
    u.destination,
    u.address,
    u.warehouses,
    u.customers,
    u.orderNos,
  ];
  (u.lines || []).forEach((x) => {
    parts.push(x.cp, x.plate, x.ocr, x.address, x.dest);
  });
  return parts
    .flat(Infinity as 1)
    .filter(Boolean)
    .join(' ')
    .toLowerCase();
}

export interface FacetGroupDef {
  key: string;
  line: 1 | 2 | 3;
  label: string;
  options: string[];
  values: (u: DispatchUnit) => string[];
  alert?: boolean;
  hideZero?: boolean;
  fixed?: boolean;
  fixedTip?: string;
}

export interface FacetOption {
  value: string;
  count: number;
  on: boolean;
  fixed?: boolean;
}

export interface ComputedFacetGroup {
  key: string;
  line: 1 | 2 | 3;
  label: string;
  alert: boolean;
  fixed: boolean;
  fixedTip: string;
  options: FacetOption[];
}

export type PickedFacets = Record<string, string[]>;

function passes(
  u: DispatchUnit,
  groups: FacetGroupDef[],
  picked: PickedFacets,
  terms: string[],
  skip?: string,
): boolean {
  if (terms.length) {
    const hay = textOf(u);
    if (!terms.some((t) => hay.includes(t))) return false;
  }
  return groups.every((g) => {
    const want = picked[g.key] || [];
    return g.key === skip || !want.length || g.values(u).some((v) => want.includes(v));
  });
}

export function filterUnits(
  units: DispatchUnit[],
  groups: FacetGroupDef[],
  picked: PickedFacets,
  query?: string,
): DispatchUnit[] {
  const terms = words(query);
  return units.filter((u) => passes(u, groups, picked, terms));
}

export function computeFacets(
  units: DispatchUnit[],
  groups: FacetGroupDef[],
  picked: PickedFacets,
  query?: string,
): ComputedFacetGroup[] {
  const terms = words(query);
  return groups.map((g) => {
    const count: Record<string, number> = {};
    const order = g.options.slice();
    const want = picked[g.key] || [];
    units.forEach((u) => {
      const ok = passes(u, groups, picked, terms, g.key);
      g.values(u).forEach((v) => {
        if (!order.includes(v)) order.push(v);
        if (ok) count[v] = (count[v] || 0) + 1;
      });
    });
    want.forEach((v) => {
      if (!order.includes(v)) order.push(v);
    });
    let opts: FacetOption[] = order.map((v) =>
      g.fixed
        ? { value: v, count: count[v] || 0, on: true, fixed: true }
        : { value: v, count: count[v] || 0, on: want.includes(v) },
    );
    if (g.hideZero && !g.fixed) {
      opts = opts.filter((o) => o.count > 0 || o.on);
    }
    return {
      key: g.key,
      label: g.label,
      alert: !!g.alert,
      fixed: !!g.fixed,
      fixedTip: g.fixedTip || '',
      line: g.line,
      options: opts,
    };
  });
}

export function toggleFacet(picked: PickedFacets, group: string, value: string): PickedFacets {
  const next: PickedFacets = { ...picked };
  const list = (picked[group] || []).slice();
  const idx = list.indexOf(value);
  if (idx >= 0) list.splice(idx, 1);
  else list.push(value);
  if (list.length) next[group] = list;
  else delete next[group];
  return next;
}

export function isUnitReady(u: DispatchUnit, confirmed: Record<string, string>): boolean {
  return !!u.canSend && (!u.ack || confirmed[u.id] === u.ack);
}

export interface SelectionBag {
  usable: DispatchUnit[];
  hidden: DispatchUnit[];
  elsewhere: DispatchUnit[];
  send: DispatchUnit[];
  blocked: DispatchUnit[];
  pages: Record<string, number>;
}

export function computeBag(
  units: DispatchUnit[],
  selected: Record<string, boolean>,
  shown: Record<string, boolean>,
  confirmed: Record<string, string>,
  onlyPage?: string,
): SelectionBag {
  const out: SelectionBag = { usable: [], hidden: [], elsewhere: [], send: [], blocked: [], pages: {} };
  units.forEach((u) => {
    if (!selected[u.id]) return;
    if (!shown[u.id]) {
      out.hidden.push(u);
      return;
    }
    if (onlyPage && u.page !== onlyPage) {
      out.elsewhere.push(u);
      return;
    }
    out.usable.push(u);
    out.pages[u.page] = (out.pages[u.page] || 0) + 1;
    (isUnitReady(u, confirmed) ? out.send : out.blocked).push(u);
  });
  return out;
}

export function exportKeys(units: DispatchUnit[]): string[] {
  return units.reduce<string[]>((acc, u) => acc.concat(u.keys, u.pendingKeys || []), []);
}

export function rowClickAction(hit: { pickCell?: boolean; control?: boolean; selection?: string }): '' | 'open' {
  return hit.pickCell || hit.control || String(hit.selection || '').trim() ? '' : 'open';
}

export function autoOpenId(
  ids: string[],
  open: string,
  opt: { wide: boolean; shut?: boolean; auto?: boolean },
): string {
  if (!opt.wide) return opt.auto ? '' : open;
  if (opt.shut) return '';
  return ids.includes(open) ? open : ids[0] || '';
}

export function stepId(ids: string[], current: string, by: number): string {
  const i = ids.indexOf(current);
  return i < 0 ? ids[0] || '' : ids[Math.max(0, Math.min(ids.length - 1, i + by))];
}

export interface FoldState {
  one: Record<string, boolean>;
  all: boolean | null;
}

export function isUnfolded(u: DispatchUnit, fold: FoldState): boolean {
  if (fold.one && fold.one[u.id] != null) return fold.one[u.id];
  if (fold.all != null) return fold.all;
  return !['ready', 'sent', 'repost', 'departed', 'signed'].includes(u.code);
}

export function reconcileDrafts(
  drafts: Record<string, DraftRecord>,
  units: DispatchUnit[],
): { keep: Record<string, DraftRecord>; lost: Record<string, string> } {
  const by: Record<string, DispatchUnit> = {};
  const keep: Record<string, DraftRecord> = {};
  const lost: Record<string, string> = {};
  units.forEach((u) => {
    by[u.id] = u;
  });
  Object.keys(drafts).forEach((id) => {
    if (by[id] && (by[id].message || '') === drafts[id].base) {
      keep[id] = drafts[id];
    } else if (by[id]) {
      lost[id] = drafts[id].text;
    }
  });
  return { keep, lost };
}

export function sumField(units: DispatchUnit[], key: 'qty' | 'volume' | 'gross'): number {
  return units.reduce((acc, u) => acc + Number(u[key] || 0), 0);
}

// ==================== 分群唯一归属与实时模拟沙盘 ====================
const BASE_SITES: Record<string, SitePoolItem[]> = {
  annto: [
    { key: '无锡', label: '无锡基干中心', full: '无锡基干中心' },
    { key: '芜湖基干', label: '芜湖基干中心', full: '芜湖基干中心' },
    { key: '芜湖清水', label: '芜湖清水基干中心', full: '芜湖清水基干中心' },
    { key: '合肥', label: '合肥基干中心', full: '合肥基干中心' },
    { key: '滁州', label: '滁州服务中心', full: '滁州服务中心' },
    { key: '武汉', label: '武汉基干中心', full: '武汉基干中心' },
    { key: '重庆', label: '重庆基干中心', full: '重庆基干中心' },
    { key: '潍坊', label: '潍坊配送中心', full: '潍坊配送中心' },
    { key: '临沂', label: '临沂配送中心', full: '临沂配送中心' },
  ],
  hengan: [
    { key: '山东基地', label: '山东基地', full: '山东基地' },
    { key: '上虞基地', label: '上虞基地', full: '上虞基地' },
    { key: '芜湖基地', label: '芜湖基地', full: '芜湖基地' },
  ],
  konka: [
    { key: '康佳', label: '康佳', full: '康佳' },
    { key: '新飞', label: '新飞', full: '新飞' },
  ],
};

export function routeSites(r?: Partial<RouteRule>): string[] {
  if (!r) return [];
  const raw = Array.isArray(r.sites) ? r.sites : String(r.words || '').split(/[,，、;；\s]+/);
  const out: string[] = [];
  raw.forEach((x) => {
    const s = String(x || '').trim();
    if (s && !out.includes(s)) out.push(s);
  });
  return out;
}

function routeForPlatform(r: Partial<RouteRule>, platform: string): boolean {
  const rp = String(r.platform || '').trim();
  return rp === '' || rp === '*' || rp === platform;
}

export function normalizeSite(platform: string, raw: string): SitePoolItem | null {
  const s = String(raw || '').trim();
  if (!s) return null;
  if (platform === 'annto') {
    if (/芜湖清水/.test(s)) {
      const qsFull = s.includes('中心') ? s : '芜湖清水基干中心';
      return { key: '芜湖清水', label: qsFull, full: qsFull };
    }
    if (/芜湖/.test(s)) {
      const whFull = s.includes('中心') ? s : '芜湖基干中心';
      return { key: '芜湖基干', label: whFull, full: whFull };
    }
    const k = s.replace(/(基干|服务|配送)中心$/, '') || s;
    return { key: k, label: s, full: s };
  }
  if (platform === 'hengan') {
    const b = `${s.replace(/基地$/, '')}基地`;
    return { key: b, label: b, full: b };
  }
  return { key: s, label: s, full: s };
}

export function sitePool(
  platform: string,
  units: DispatchUnit[],
  metaSites: string[],
  excelOnlySites: string[],
): SitePoolItem[] {
  if (!platform || platform === '*') {
    const merged: SitePoolItem[] = [];
    const seenAll: Record<string, number> = {};
    ['annto', 'hengan', 'konka'].forEach((p) => {
      sitePool(p, units, metaSites, excelOnlySites).forEach((item) => {
        if (!seenAll[item.key]) {
          seenAll[item.key] = 1;
          merged.push(item);
        }
      });
    });
    return merged;
  }
  const excl = (excelOnlySites || []).map((x) => String(x || '').trim()).filter(Boolean);
  const excluded = (obj: SitePoolItem) =>
    excl.some((e) => e === obj.full || obj.full.includes(e) || e.includes(obj.key));

  const out: SitePoolItem[] = [];
  const byKey: Record<string, SitePoolItem> = {};
  const pushRaw = (raw: string | SitePoolItem, fromData: boolean) => {
    const obj = typeof raw === 'string' ? normalizeSite(platform, raw) : raw;
    if (!obj || !obj.key || (platform === 'annto' && excluded(obj))) return;
    if (byKey[obj.key]) {
      if (fromData && obj.full && (platform !== 'annto' || obj.full.includes('中心'))) {
        byKey[obj.key].label = obj.label;
        byKey[obj.key].full = obj.full;
      }
      return;
    }
    const item: SitePoolItem = { key: obj.key, label: obj.label, full: obj.full };
    byKey[obj.key] = item;
    out.push(item);
  };

  (BASE_SITES[platform] || []).forEach((x) => pushRaw(x, false));
  (units || []).forEach((u) => {
    if (!u || u.platform !== platform || u.page === 'plan') return;
    const s = platform === 'konka' ? u.routeSite : u.routeSite || u.site;
    if (s) pushRaw(s, true);
  });
  if (platform === 'annto') {
    (metaSites || []).forEach((s) => pushRaw(s, true));
  }
  return out;
}

function kwMatchesSite(kw: string, site: SitePoolItem): boolean {
  return kw === '*' || site.full.includes(kw) || site.key.includes(kw);
}

export function matchRoute(
  routes: Partial<RouteRule>[],
  platform: string,
  site: string,
): { route: Partial<RouteRule>; index: number; via: 'match' | 'default' } | null {
  const s = String(site || '').trim();
  let fallback: { route: Partial<RouteRule>; index: number; via: 'default' } | null = null;
  for (let i = 0; i < (routes || []).length; i++) {
    const r = routes[i];
    if (!routeForPlatform(r, platform)) continue;
    const kws = routeSites(r);
    if (kws.length && (kws.includes('*') || kws.some((k) => s.includes(k)))) {
      return { route: r, index: i, via: 'match' };
    }
    if (r.isDefault && !fallback) {
      fallback = { route: r, index: i, via: 'default' };
    }
  }
  return fallback;
}

export function siteOwners(
  routes: RouteRule[],
  platform: string,
  pool: SitePoolItem[],
): { owners: Record<string, number>; extras: Record<number, string[]> } {
  const owners: Record<string, number> = {};
  const extras: Record<number, string[]> = {};
  pool.forEach((s) => {
    owners[s.key] = -1;
  });
  pool.forEach((s) => {
    for (let i = 0; i < routes.length; i++) {
      const r = routes[i];
      if (!routeForPlatform(r, platform)) continue;
      const kws = routeSites(r);
      if (kws.length && kws.some((k) => kwMatchesSite(k, s))) {
        owners[s.key] = i;
        break;
      }
    }
  });
  routes.forEach((r, i) => {
    if (!routeForPlatform(r, platform)) return;
    extras[i] = routeSites(r).filter((k) => k !== '*' && !pool.some((s) => kwMatchesSite(k, s)));
  });
  return { owners, extras };
}

export function toggleRouteSite(
  routes: RouteRule[],
  routeIndex: number,
  siteObj: SitePoolItem,
  pool: SitePoolItem[],
): RouteRule[] {
  const next = routes.map((r) => {
    const kws = routeSites(r);
    return { ...r, sites: kws, words: kws.join('、') };
  });
  const r = next[routeIndex];
  if (!r || !siteObj) return next;
  const plat = r.platform || 'annto';
  const own = siteOwners(next, plat, pool);
  const cur = own.owners[siteObj.key];
  if (cur >= 0 && cur !== routeIndex) return next;
  const kws = routeSites(r);
  const out: string[] = [];
  const add = (k: string) => {
    if (k && !out.includes(k)) out.push(k);
  };
  if (cur === routeIndex) {
    kws.forEach((k) => {
      if (!kwMatchesSite(k, siteObj)) {
        add(k);
        return;
      }
      pool.forEach((s) => {
        if (s.key !== siteObj.key && own.owners[s.key] === routeIndex && kwMatchesSite(k, s)) add(s.key);
      });
    });
  } else {
    kws.forEach(add);
    add(siteObj.key);
  }
  r.sites = out;
  r.words = out.join('、');
  return next;
}

export function simulateRoutes(
  routes: RouteRule[],
  units: DispatchUnit[],
  drafts: Record<string, DraftRecord>,
): SimResult {
  const groups: SimGroup[] = routes.map((r, i) => ({
    index: i,
    groupName: String(r.groupName || '').trim() || `未命名群 ${i + 1}`,
    platform: String(r.platform || '').trim(),
    bound: !!String(r.chatId || '').trim(),
    isDefault: !!r.isDefault,
    items: [],
    readyCount: 0,
    heldCount: 0,
    sentCount: 0,
  }));
  const unmatched: SimEntry[] = [];
  units.forEach((u) => {
    const hit = matchRoute(routes, u.platform, u.routeSite || u.site || '');
    const text = (drafts[u.id] && drafts[u.id].text) || u.message || '';
    const bucket: 'ready' | 'held' | 'sent' =
      u.code === 'ready' || u.code === 'repost' ? 'ready' : u.code === 'sent' ? 'sent' : 'held';
    const entry: SimEntry = { unit: u, via: hit ? hit.via : 'none', text, bucket };
    if (hit && groups[hit.index]) {
      const g = groups[hit.index];
      g.items.push(entry);
      if (bucket === 'ready') g.readyCount++;
      else if (bucket === 'sent') g.sentCount++;
      else g.heldCount++;
    } else {
      unmatched.push(entry);
    }
  });
  return { groups, unmatched };
}
