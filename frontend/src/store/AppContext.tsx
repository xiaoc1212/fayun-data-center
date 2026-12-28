import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { App as AntdApp } from 'antd';
import { apiRequest, makeJobId, subscribeProgressSSE } from '../api/client';
import { dayAgo, nowStr } from '../core/format';
import { reconcileDrafts } from '../core/viewModel';
import type {
  AccountInfo,
  ConfigData,
  CustomRuleItem,
  DispatchUnit,
  DraftRecord,
  ImportPreviewResponse,
  MetaData,
  OverviewResponse,
  PlatformKey,
  PlatformState,
  PolicyResponse,
  PreviewGroup,
  ProgressJob,
  RecordsResponse,
  RulePreviewResponse,
  RulesResponse,
  ViewKey,
} from '../types/api';

export interface ConfirmState {
  source: PlatformKey;
  snapshot: string;
  groups: PreviewGroup[];
  test: boolean;
  ack: boolean;
  personal: boolean;
  personalTarget: string;
  done: boolean;
  busy: boolean;
  note?: string;
  files?: Array<{ platform: PlatformKey; file_path: string }>;
}

const PLAT_LABELS: Record<PlatformKey, string> = { annto: '安得', hengan: '恒安', konka: '敏思达' };
const VALID_VIEWS: ViewKey[] = [
  'annto', 'hengan', 'konka', 'groups', 'tasks', 'records',
  'accounts', 'alias', 'policy', 'bot', 'init', 'data',
];

function accFullName(a: AccountInfo): string {
  return a.platform === 'konka' ? a.name : `${a.platformLabel || PLAT_LABELS[a.platform]}${a.name}`;
}

function overviewSig(ov: OverviewResponse): string {
  return JSON.stringify([
    (ov.items || []).map((x) => [x.id, x.bucket, x.statusTag, x.messageText]),
    (ov.units?.konka || []).map((u) => [u.id, u.code, u.qty]),
  ]);
}

interface AppContextValue {
  view: ViewKey;
  go: (v: ViewKey) => void;
  overview: OverviewResponse | null;
  overviewErr: string;
  anntoState: PlatformState | null;
  henganState: PlatformState | null;
  konkaState: PlatformState | null;
  config: ConfigData | null;
  meta: MetaData | null;
  policy: PolicyResponse | null;
  records: RecordsResponse | null;
  rulesData: RulesResponse | null;
  accounts: AccountInfo[];
  pendingBg: boolean;
  oldService: boolean;
  loading: boolean;

  range: Record<PlatformKey, { from: string; to: string }>;
  dirtyRange: Record<PlatformKey, boolean>;
  setDateRange: (p: PlatformKey, from: string, to: string) => void;
  sel: Record<string, boolean>;
  clearSelection: (ids: string[]) => void;
  setSel: React.Dispatch<React.SetStateAction<Record<string, boolean>>>;
  moved: Record<string, string>;
  setMoved: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  drafts: Record<string, DraftRecord>;
  setDrafts: React.Dispatch<React.SetStateAction<Record<string, DraftRecord>>>;
  lostDrafts: Record<string, string>;
  setLostDrafts: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  openId: string;
  setOpenId: React.Dispatch<React.SetStateAction<string>>;
  autoOpened: boolean;
  setAutoOpened: React.Dispatch<React.SetStateAction<boolean>>;
  pageSize: number;
  setPageSize: (sz: number) => void;
  lastExport: Record<string, string>;
  busy: Record<string, boolean>;

  // Cross-page jump bridge (detail pane -> alias new rule with city)
  pendingAliasCity: string | null;
  clearPendingAliasCity: () => void;
  jumpNewAlias: (city: string) => void;

  // Send preview
  confirm: ConfirmState | null;
  setConfirm: React.Dispatch<React.SetStateAction<ConfirmState | null>>;
  openConfirm: (source: PlatformKey, picked: DispatchUnit[]) => Promise<void>;
  executeSend: () => Promise<void>;

  // Progress SSE
  jobs: ProgressJob[];
  progOpen: boolean;
  setProgOpen: React.Dispatch<React.SetStateAction<boolean>>;
  dismissFinishedJobs: () => void;
  cancelJobs: (scope?: string) => Promise<void>;

  // Platform operations
  refresh: (selectAfterQuery?: PlatformKey) => Promise<void>;
  queryAnnto: (accountKeys: string[], totalCount: number) => Promise<void>;
  queryHengan: (baseKeys: string[], totalCount: number) => Promise<void>;
  queryKonka: (accountKeys: string[]) => Promise<void>;
  queryInitPlatforms: (days: number, plats: PlatformKey[]) => Promise<void>;
  exportPlatform: (p: PlatformKey, body: { keys?: string[]; scope?: 'excelOnly' }) => Promise<void>;
  exportAnnto: (body: { keys?: string[]; scope?: 'excelOnly' }) => Promise<void>;
  saveDriverPlate: (site: string, driver: string, plate: string) => Promise<boolean>;
  confirmKonkaDepart: (key: string, departed: boolean) => Promise<void>;
  resolveUncertain: (u: DispatchUnit, action: 'mark_sent' | 'allow_retry') => Promise<void>;
  resolveAttempt: (platform: PlatformKey, key: string, action: 'mark_sent' | 'allow_retry', attemptId?: number) => Promise<boolean>;

  // Maintenance operations
  loadRules: () => Promise<void>;
  previewRule: (body: CustomRuleItem) => Promise<RulePreviewResponse | null>;
  saveRule: (body: CustomRuleItem) => Promise<boolean>;
  deleteRule: (id: string | number) => Promise<boolean>;
  reloadRules: () => Promise<void>;
  saveConfig: (body: Record<string, unknown>) => Promise<boolean>;
  saveHenganConfig: (body: Record<string, unknown>) => Promise<boolean>;
  runBotCommand: (text: string) => Promise<string>;
  loginAccount: (platform: PlatformKey, key: string, fresh?: boolean) => Promise<void>;
  renameAccount: (platform: PlatformKey, key: string, remark: string) => Promise<void>;
  checkAccounts: (target?: { platform: PlatformKey; key: string }) => Promise<void>;
  backupLedger: () => Promise<{ ok: boolean; snap?: string }>;
  restoreLedger: (backup?: string) => Promise<boolean>;
  baselineInit: (platforms: PlatformKey[]) => Promise<{ ok: boolean; snap?: string; message?: string }>;
  exportBundle: () => Promise<string>;
  importHistory: (sourcePath: string, dryRun: boolean) => Promise<ImportPreviewResponse | null>;
  clearView: (platform: PlatformKey) => Promise<void>;

  openLocalPath: (path: string, dirOnly?: boolean) => Promise<void>;
  syncBgState: () => Promise<void>;
  triggerLogin: (platform: PlatformKey, key: string) => Promise<void>;
  copyText: (text: string) => void;
}

const AppContext = createContext<AppContextValue | null>(null);

export const AppProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { message } = AntdApp.useApp();

  const [view, setView] = useState<ViewKey>(() => {
    const h = window.location.hash.slice(1);
    if (h === 'settings') return 'accounts';
    if (VALID_VIEWS.includes(h as ViewKey)) return h as ViewKey;
    try {
      const last = localStorage.getItem('console.platform') as ViewKey;
      if (last === 'annto' || last === 'hengan' || last === 'konka') return last;
    } catch {
      // ignore
    }
    return 'annto';
  });

  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [overviewErr, setOverviewErr] = useState('');
  const [anntoState, setAnntoState] = useState<PlatformState | null>(null);
  const [henganState, setHenganState] = useState<PlatformState | null>(null);
  const [konkaState, setKonkaState] = useState<PlatformState | null>(null);
  const [config, setConfig] = useState<ConfigData | null>(null);
  const [meta, setMeta] = useState<MetaData | null>(null);
  const [policy, setPolicy] = useState<PolicyResponse | null>(null);
  const [records, setRecords] = useState<RecordsResponse | null>(null);
  const [rulesData, setRulesData] = useState<RulesResponse | null>(null);
  const [accounts, setAccounts] = useState<AccountInfo[]>([]);
  const [pendingBg, setPendingBg] = useState(false);
  const [oldService, setOldService] = useState(false);
  const [loading, setLoading] = useState(true);

  const [range, setRange] = useState<Record<PlatformKey, { from: string; to: string }>>({
    annto: { from: dayAgo(2), to: dayAgo(0) },
    hengan: { from: dayAgo(0), to: dayAgo(0) },
    konka: { from: dayAgo(6), to: dayAgo(0) },
  });
  const [dirtyRange, setDirtyRange] = useState<Record<PlatformKey, boolean>>({
    annto: false,
    hengan: false,
    konka: false,
  });

  const [sel, setSel] = useState<Record<string, boolean>>({});
  const [moved, setMoved] = useState<Record<string, string>>({});
  const clearSelection = useCallback((ids: string[]) => {
    function remove<T>(prev: Record<string, T>) {
      const next = { ...prev };
      ids.forEach((id) => delete next[id]);
      return next;
    }
    setSel(remove);
    setMoved(remove);
  }, []);
  const [drafts, setDrafts] = useState<Record<string, DraftRecord>>({});
  const [lostDrafts, setLostDrafts] = useState<Record<string, string>>({});
  const [openId, setOpenId] = useState('');
  const [autoOpened, setAutoOpened] = useState(false);
  const [pageSize, setPageSizeState] = useState<number>(() => {
    try {
      const saved = localStorage.getItem('console.pageSize');
      if (saved !== null && saved !== '') return Number(saved);
    } catch {
      // ignore
    }
    return 20;
  });
  const [lastExport, setLastExport] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [confirm, setConfirm] = useState<ConfirmState | null>(null);
  const [pendingAliasCity, setPendingAliasCity] = useState<string | null>(null);

  const [jobMap, setJobMap] = useState<Record<string, ProgressJob>>({});
  const [jobOrder, setJobOrder] = useState<string[]>([]);
  const [progOpen, setProgOpen] = useState(false);

  const sseMapRef = useRef<Record<string, EventSource>>({});
  const statesRef = useRef<Record<PlatformKey, PlatformState | null>>({ annto: null, hengan: null, konka: null });
  const overviewRef = useRef<OverviewResponse | null>(null);
  const draftsRef = useRef<Record<string, DraftRecord>>({});
  const dirtyRef = useRef(dirtyRange);
  const busyRef = useRef(busy);
  const viewRef = useRef(view);
  const loginStateRef = useRef<Record<string, string>>({});
  const pollTimerRef = useRef<number | null>(null);

  statesRef.current = { annto: anntoState, hengan: henganState, konka: konkaState };
  overviewRef.current = overview;
  draftsRef.current = drafts;
  dirtyRef.current = dirtyRange;
  busyRef.current = busy;
  viewRef.current = view;

  const setBusyFlag = useCallback((k: string, on: boolean) => {
    setBusy((prev) => {
      if (on) return { ...prev, [k]: true };
      const next = { ...prev };
      delete next[k];
      return next;
    });
  }, []);

  const setPageSize = useCallback((sz: number) => {
    setPageSizeState(sz);
    try {
      localStorage.setItem('console.pageSize', String(sz));
    } catch {
      // ignore
    }
  }, []);

  const setDateRange = useCallback((p: PlatformKey, from: string, to: string) => {
    setRange((prev) => ({ ...prev, [p]: { from, to } }));
    setDirtyRange((prev) => ({ ...prev, [p]: true }));
  }, []);

  const upsertJob = useCallback((j: ProgressJob) => {
    if (!j || !j.jobId) return;
    setJobMap((prev) => ({ ...prev, [j.jobId]: j }));
    setJobOrder((prev) => (prev.includes(j.jobId) ? prev : [...prev.slice(-5), j.jobId]));
    if (j.extra?.accounts) {
      setAccounts(j.extra.accounts);
    }
  }, []);

  const dismissFinishedJobs = useCallback(() => {
    setJobOrder((prev) => {
      const keepIds: string[] = [];
      setJobMap((m) => {
        const next: Record<string, ProgressJob> = {};
        prev.forEach((id) => {
          if (m[id]?.status === 'running') {
            keepIds.push(id);
            next[id] = m[id];
          }
        });
        return next;
      });
      return keepIds;
    });
  }, []);

  const attachSSE = useCallback(
    (jobId: string, title: string, scope: string) => {
      if (!jobId) return;
      upsertJob({
        jobId,
        scope,
        title,
        status: 'running',
        pct: 4,
        step: '正在连接服务端…',
        logs: [{ ts: nowStr().slice(11), msg: title }],
        elapsedSec: 0,
        cancellable: scope !== 'send',
        _clientAt: Date.now(),
      });
      if (sseMapRef.current[jobId]) {
        try {
          sseMapRef.current[jobId].close();
        } catch {
          // ignore
        }
        delete sseMapRef.current[jobId];
      }
      const es = subscribeProgressSSE(
        jobId,
        (list, done) => {
          list.forEach((j) => {
            upsertJob({
              ...j,
              _clientAt: Date.now() - (j.elapsedSec || 0) * 1000,
            });
          });
          if (done) delete sseMapRef.current[jobId];
        },
        () => {
          delete sseMapRef.current[jobId];
          apiRequest<{ ok: boolean; jobs?: ProgressJob[] }>(`/api/v2/progress?jobId=${encodeURIComponent(jobId)}`).then(
            (d) => {
              if (d.ok && d.jobs?.length) d.jobs.forEach(upsertJob);
            },
          );
        },
      );
      if (es) sseMapRef.current[jobId] = es;
    },
    [upsertJob],
  );

  const watchLogin = useCallback(
    (list: AccountInfo[], triggerRefresh: () => void) => {
      let waiting = false;
      let finished = false;
      list.forEach((a) => {
        const k = `${a.platform}:${a.key}`;
        const was = loginStateRef.current[k];
        if (a.loginState === 'waiting') waiting = true;
        else if (was === 'waiting') {
          finished = true;
          if (a.loginState === 'ok') message.success(`${accFullName(a)}登录成功。重新获取后就能看到它的车。`);
          else message.error(`${accFullName(a)}：${a.loginMessage || '没有登录成功'}`);
        }
        loginStateRef.current[k] = a.loginState || '';
      });
      if (finished) {
        triggerRefresh();
        return;
      }
      if (waiting && !pollTimerRef.current) {
        pollTimerRef.current = window.setTimeout(async () => {
          pollTimerRef.current = null;
          const d = await apiRequest<{ ok: boolean; accounts?: AccountInfo[] }>('/api/v2/accounts');
          if (d.ok && d.accounts) {
            setAccounts(d.accounts);
            watchLogin(d.accounts, triggerRefresh);
          }
        }, 3500);
      }
    },
    [message],
  );

  const refresh = useCallback(
    async (selectAfterQuery?: PlatformKey) => {
      const beforeUnits: Record<PlatformKey, DispatchUnit[]> = {
        annto: overviewRef.current?.units?.annto || [],
        hengan: overviewRef.current?.units?.hengan || [],
        konka: overviewRef.current?.units?.konka || [],
      };
      const prevRev: Record<PlatformKey, string> = {
        annto: statesRef.current.annto?.revision || statesRef.current.annto?.exportedAt || statesRef.current.annto?.queriedAt || '',
        hengan: statesRef.current.hengan?.revision || statesRef.current.hengan?.exportedAt || statesRef.current.hengan?.queriedAt || '',
        konka: statesRef.current.konka?.revision || statesRef.current.konka?.exportedAt || statesRef.current.konka?.queriedAt || '',
      };

      const [ovRes, cfgRes, metaRes, anntoRes, henganRes, konkaRes, recRes, polRes] = await Promise.all([
        apiRequest<OverviewResponse>('/api/v2/overview'),
        apiRequest<{ ok: boolean; config: ConfigData }>('/api/config'),
        apiRequest<{ ok: boolean; meta: MetaData }>('/api/meta'),
        apiRequest<PlatformState>('/api/v2/annto-state'),
        apiRequest<PlatformState>('/api/hengan/state'),
        apiRequest<PlatformState>('/api/konka/state'),
        apiRequest<RecordsResponse>('/api/v2/records'),
        policy ? Promise.resolve(policy) : apiRequest<PolicyResponse>('/api/v2/policy'),
      ]);

      if (polRes && 'ok' in polRes && polRes.ok) setPolicy(polRes);
      setPendingBg(false);
      setOldService(anntoRes._http === 404 || (anntoRes._http === 200 && anntoRes.supportsWorkspace !== true));

      let latestAccounts: AccountInfo[] = [];
      if (ovRes.ok) {
        setOverview(ovRes);
        setOverviewErr('');
        latestAccounts = ovRes.accounts || [];
        setAccounts(latestAccounts);
      } else {
        setOverview(null);
        setOverviewErr(ovRes.message || '没有读到内容');
        if (!ovRes._down) {
          const accRes = await apiRequest<{ ok: boolean; accounts?: AccountInfo[] }>('/api/v2/accounts');
          if (accRes.ok && accRes.accounts) {
            latestAccounts = accRes.accounts;
            setAccounts(latestAccounts);
          }
        }
      }

      if (cfgRes.ok && cfgRes.config) setConfig(cfgRes.config);
      if (metaRes.ok && metaRes.meta) setMeta(metaRes.meta);
      if (recRes.ok) setRecords(recRes);

      const nextStates: Record<PlatformKey, PlatformState | null> = {
        annto: anntoRes && anntoRes.ok !== false ? anntoRes : statesRef.current.annto,
        hengan: henganRes && henganRes.ok !== false ? henganRes : statesRef.current.hengan,
        konka: konkaRes && konkaRes.ok !== false ? konkaRes : statesRef.current.konka,
      };
      setAnntoState(nextStates.annto);
      setHenganState(nextStates.hengan);
      setKonkaState(nextStates.konka);

      (['annto', 'hengan', 'konka'] as PlatformKey[]).forEach((p) => {
        const st = nextStates[p];
        if (st && st.start && st.end && !dirtyRef.current[p]) {
          setRange((prev) => ({
            ...prev,
            [p]: { from: st.start!.slice(0, 10), to: st.end!.slice(0, 10) },
          }));
        }
      });

      const validIds = new Set<string>();
      if (ovRes.ok) {
        (['annto', 'hengan', 'konka'] as PlatformKey[]).forEach((p) => {
          (ovRes.units?.[p] || []).forEach((u) => validIds.add(u.id));
        });
      }

      // Track refreshed platforms to reset their selection/confirmed and reconcile drafts
      const updatedPlatforms: PlatformKey[] = [];
      (['annto', 'hengan', 'konka'] as PlatformKey[]).forEach((p) => {
        const nextSt = nextStates[p];
        const nextRev = nextSt?.revision || nextSt?.exportedAt || nextSt?.queriedAt || '';
        if (prevRev[p] && nextRev && prevRev[p] !== nextRev) {
          updatedPlatforms.push(p);
        }
      });

      if (ovRes.ok && ovRes.ledger?.corrupt) {
        setSel({});
        setMoved({});
      } else if (updatedPlatforms.length && ovRes.ok) {
        const known = new Set<string>();
        updatedPlatforms.forEach((p) => {
          beforeUnits[p].forEach((u) => known.add(u.id));
          (ovRes.units?.[p] || []).forEach((u) => known.add(u.id));
        });
        setSel((prev) => {
          const next: Record<string, boolean> = {};
          Object.keys(prev).forEach((id) => {
            if (!known.has(id) && validIds.has(id)) next[id] = true;
          });
          if (selectAfterQuery) {
            (ovRes.units?.[selectAfterQuery] || []).forEach((u) => {
              if (u.defaultChecked) next[u.id] = true;
            });
          }
          return next;
        });
        setMoved((prev) => {
          const next = { ...prev };
          known.forEach((id) => delete next[id]);
          return next;
        });
        let nextDrafts = { ...draftsRef.current };
        const newLost: Record<string, string> = {};
        updatedPlatforms.forEach((p) => {
          const pKnown = new Set([...beforeUnits[p], ...(ovRes.units?.[p] || [])].map((u) => u.id));
          const mine: Record<string, DraftRecord> = {};
          Object.keys(nextDrafts).forEach((id) => {
            if (pKnown.has(id)) {
              mine[id] = nextDrafts[id];
              delete nextDrafts[id];
            }
          });
          const rec = reconcileDrafts(mine, ovRes.units?.[p] || []);
          nextDrafts = { ...nextDrafts, ...rec.keep };
          Object.assign(newLost, rec.lost);
        });
        setDrafts(nextDrafts);
        if (Object.keys(newLost).length) setLostDrafts((prev) => ({ ...prev, ...newLost }));
      } else if (selectAfterQuery && ovRes.ok) {
        setSel((prev) => {
          const next = { ...prev };
          (ovRes.units?.[selectAfterQuery] || []).forEach((u) => {
            if (u.defaultChecked) next[u.id] = true;
          });
          return next;
        });
      } else if (ovRes.ok) {
        setSel((prev) => {
          const next: Record<string, boolean> = {};
          Object.keys(prev).forEach((id) => {
            if (validIds.has(id)) next[id] = true;
          });
          return next;
        });
      }

      setLoading(false);
      if (latestAccounts.length) watchLogin(latestAccounts, () => { refresh(); });
    },
    [policy, watchLogin],
  );

  const loadRules = useCallback(async () => {
    const d = await apiRequest<RulesResponse>('/api/v2/rules');
    if (d.ok) setRulesData(d);
    else message.error(d.message || '规则读取失败');
  }, [message]);

  useEffect(() => {
    refresh();
    if (view === 'alias') loadRules();
    apiRequest<{ ok: boolean; active?: ProgressJob[] }>('/api/v2/progress').then((d) => {
      if (d.ok && d.active?.length) {
        d.active.forEach((j) => {
          upsertJob({ ...j, _clientAt: Date.now() - (j.elapsedSec || 0) * 1000 });
          attachSSE(j.jobId, j.title, j.scope);
        });
      }
    });

    // 60s background check for new server updates / Hengan time-gate clock tick
    const bgTimer = window.setInterval(async () => {
      if (document.hidden || viewRef.current === 'confirm' || Object.keys(busyRef.current).length) return;
      const d = await apiRequest<OverviewResponse>('/api/v2/overview');
      if (!d.ok) {
        if (overviewRef.current && !d._down) refresh();
        return;
      }
      if (!overviewRef.current || overviewRef.current.ledger.corrupt !== d.ledger.corrupt) {
        refresh();
        return;
      }
      const changed = overviewSig(d) !== overviewSig(overviewRef.current) || !!d.platformMeta?.annto?.hasBackgroundUpdate;
      setAccounts(d.accounts || []);
      if (changed) {
        setPendingBg(true);
      } else if (viewRef.current === 'hengan') {
        const activeTag = document.activeElement?.tagName || '';
        if (activeTag !== 'TEXTAREA' && activeTag !== 'INPUT') {
          setOverview((prev) => (prev ? { ...prev, units: d.units, now: d.now } : d));
        }
      }
    }, 60000);

    return () => {
      window.clearInterval(bgTimer);
      if (pollTimerRef.current) window.clearTimeout(pollTimerRef.current);
      Object.values(sseMapRef.current).forEach((es) => {
        try {
          es.close();
        } catch {
          // ignore
        }
      });
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const go = useCallback(
    (v: ViewKey) => {
      if (v !== 'confirm') {
        setOpenId('');
        setConfirm(null);
        try {
          window.history.replaceState(null, '', `#${v}`);
        } catch {
          // ignore
        }
      }
      if (v === 'annto' || v === 'hengan' || v === 'konka') {
        try {
          localStorage.setItem('console.platform', v);
        } catch {
          // ignore
        }
      }
      setView(v);
      window.scrollTo(0, 0);
      if (v === 'records') refresh();
      if (v === 'alias' && !rulesData) loadRules();
    },
    [loadRules, refresh, rulesData],
  );

  const jumpNewAlias = useCallback(
    (city: string) => {
      setPendingAliasCity(city);
      go('alias');
    },
    [go],
  );

  const clearPendingAliasCity = useCallback(() => setPendingAliasCity(null), []);

  // ==================== Queries ====================
  const runPlatformQuery = useCallback(
    async (
      platform: PlatformKey,
      from: string,
      to: string,
      keys: string[],
      totalCount: number,
      silentAfter?: boolean,
    ) => {
      const jobId = makeJobId(platform);
      if (platform === 'annto') {
        const sendKeys = keys.length === totalCount ? [] : keys;
        attachSSE(jobId, `联网获取安得 · ${sendKeys.length ? '部分账号' : '全部账号'}（${from} ~ ${to}）`, 'annto');
        const d = await apiRequest<{ ok?: boolean; cancelled?: boolean; message?: string; refreshedCount?: number; summaryRows?: unknown[]; accountResults?: Array<{ ok: boolean }> }>(
          '/api/export',
          { workspace: true, start: from, end: to, accounts: sendKeys, force: true, jobId },
        );
        const reports = d.accountResults;
        if (d.ok && reports?.length && !reports.some((r) => r.ok)) {
          return { ok: false, cancelled: false, message: '本次获取失败，已保留上次数据', count: 0 };
        }
        return {
          ok: !!d.ok,
          cancelled: !!d.cancelled,
          message: d.message,
          count: d.refreshedCount ?? (d.summaryRows || []).length,
        };
      }
      if (platform === 'hengan') {
        const sendKeys = keys.length === totalCount ? [] : keys;
        attachSSE(jobId, `联网获取恒安 · ${sendKeys.length ? '部分基地' : '全部基地'}（${from} ~ ${to}）`, 'hengan');
        const d = await apiRequest<{ ok?: boolean; cancelled?: boolean; message?: string; refreshedCount?: number; results?: Array<{ ok: boolean }> }>(
          '/api/hengan/query',
          { start: from, end: to, bases: sendKeys, force: true, jobId },
        );
        if (d.ok && d.results?.length && !d.results.some((r) => r.ok)) {
          return { ok: false, cancelled: false, message: '本次获取失败，已保留上次数据', count: 0 };
        }
        return { ok: !!d.ok, cancelled: !!d.cancelled, message: d.message, count: d.refreshedCount || 0 };
      }
      const sendKeys = keys.length ? keys : ['konka', 'xinfei'];
      attachSSE(jobId, `联网获取敏思达 · ${sendKeys.length === 1 ? '部分账号' : '全部账号'}（${from} ~ ${to}）`, 'konka');
      const d = await apiRequest<{ ok?: boolean; cancelled?: boolean; message?: string; rows?: unknown[]; results?: Array<{ ok: boolean }> }>(
        '/api/konka/query',
        { start: from, end: to, accounts: sendKeys, jobId },
      );
      if (d.ok && d.results?.length && !d.results.some((r) => r.ok)) {
        return { ok: false, cancelled: false, message: '本次获取失败，已保留上次数据', count: 0 };
      }
      if (!silentAfter) {
        // konka query state refreshed by refresh()
      }
      return { ok: !!d.ok, cancelled: !!d.cancelled, message: d.message, count: (d.rows || []).length };
    },
    [attachSSE],
  );

  const queryAnnto = useCallback(
    async (accountKeys: string[], totalCount: number) => {
      if (!accountKeys.length) {
        message.warning('请先勾选要更新的账号。');
        return;
      }
      dismissFinishedJobs();
      setBusyFlag('query', true);
      const r = range.annto;
      const res = await runPlatformQuery('annto', r.from, r.to, accountKeys, totalCount);
      setBusyFlag('query', false);
      if (res.cancelled) message.info('已中止获取，之前的数据仍保留。');
      else if (res.ok) {
        setDirtyRange((prev) => ({ ...prev, annto: false }));
        message.success(`获取完成：安得 ${res.count} 行数据。`);
      } else {
        message.error(`安得获取失败：${(res.message || '原因不明').split('\n')[0]}`);
      }
      await refresh(res.ok ? 'annto' : undefined);
    },
    [dismissFinishedJobs, message, range.annto, refresh, runPlatformQuery, setBusyFlag],
  );

  const queryHengan = useCallback(
    async (baseKeys: string[], totalCount: number) => {
      if (!baseKeys.length) {
        message.warning('请先勾选要更新的基地。');
        return;
      }
      dismissFinishedJobs();
      setBusyFlag('query', true);
      const r = range.hengan;
      const res = await runPlatformQuery('hengan', r.from, r.to, baseKeys, totalCount);
      setBusyFlag('query', false);
      if (res.cancelled) message.info('已中止获取，之前的数据仍保留。');
      else if (res.ok) {
        setDirtyRange((prev) => ({ ...prev, hengan: false }));
        message.success(`获取完成：恒安 ${res.count} 行数据。`);
      } else {
        message.error(`恒安获取失败：${(res.message || '原因不明').split('\n')[0]}`);
      }
      await refresh(res.ok ? 'hengan' : undefined);
    },
    [dismissFinishedJobs, message, range.hengan, refresh, runPlatformQuery, setBusyFlag],
  );

  const queryKonka = useCallback(
    async (accountKeys: string[]) => {
      if (!accountKeys.length) {
        message.warning('请先勾选要更新的账号。');
        return;
      }
      dismissFinishedJobs();
      setBusyFlag('query', true);
      const r = range.konka;
      const res = await runPlatformQuery('konka', r.from, r.to, accountKeys, 2);
      setBusyFlag('query', false);
      if (res.cancelled) message.info('已中止获取，之前的数据仍保留。');
      else if (res.ok) {
        setDirtyRange((prev) => ({ ...prev, konka: false }));
        message.success(`获取完成：敏思达 ${res.count} 行数据。`);
      } else {
        message.error(`敏思达获取失败：${(res.message || '原因不明').split('\n')[0]}`);
      }
      await refresh(res.ok ? 'konka' : undefined);
    },
    [dismissFinishedJobs, message, range.konka, refresh, runPlatformQuery, setBusyFlag],
  );

  const queryInitPlatforms = useCallback(
    async (days: number, plats: PlatformKey[]) => {
      if (!plats.length) {
        message.warning('请先勾选至少一个平台。');
        return;
      }
      const from = dayAgo(days - 1);
      const to = dayAgo(0);
      dismissFinishedJobs();
      setBusyFlag('query', true);
      const results = await Promise.all(
        plats.map(async (p) => ({
          p,
          res: await runPlatformQuery(p, from, to, p === 'konka' ? ['konka', 'xinfei'] : [], 0, true),
        })),
      );
      setBusyFlag('query', false);
      const good = results.filter((x) => x.res.ok);
      const bad = results.filter((x) => !x.res.ok && !x.res.cancelled);
      good.forEach((x) => {
        setRange((prev) => ({ ...prev, [x.p]: { from, to } }));
        setDirtyRange((prev) => ({ ...prev, [x.p]: false }));
      });
      if (bad.length) {
        message.error(bad.map((x) => `${PLAT_LABELS[x.p]}获取失败：${(x.res.message || '原因不明').split('\n')[0]}`).join('；'));
      } else if (good.length) {
        message.success(`获取完成：${good.map((x) => `${PLAT_LABELS[x.p]} ${x.res.count} 行数据`).join('，')}。`);
      }
      await refresh();
    },
    [dismissFinishedJobs, message, refresh, runPlatformQuery, setBusyFlag],
  );

  // ==================== Exports & Platform-specific ====================
  const exportPlatform = useCallback(
    async (p: PlatformKey, body: { keys?: string[]; scope?: 'excelOnly' }) => {
      const st = statesRef.current[p];
      if (!st || busyRef.current.exporting) return;
      if (body.keys && !body.keys.length) return;
      setBusyFlag('exporting', true);
      const rev = st.revision || st.exportedAt || st.queriedAt;
      const d = await apiRequest<{ ok: boolean; message?: string; path?: string; fileName?: string; count?: number }>(
        '/api/v2/export-selected',
        { platform: p, revision: rev, ...body },
      );
      setBusyFlag('exporting', false);
      if (d.ok && d.path) {
        setLastExport((prev) => ({ ...prev, [p]: d.path! }));
        message.success(`已导出 ${d.count} 行 · ${d.fileName}`);
      } else {
        message.error(d.message || '导出失败');
      }
    },
    [message, setBusyFlag],
  );

  const exportAnnto = useCallback(
    (body: { keys?: string[]; scope?: 'excelOnly' }) => exportPlatform('annto', body),
    [exportPlatform],
  );

  const saveDriverPlate = useCallback(
    async (site: string, driver: string, plate: string) => {
      setBusyFlag('plate', true);
      const d = await apiRequest('/api/v2/driver-plate', { site, driver, plate });
      setBusyFlag('plate', false);
      if (d.ok) {
        message.success(d.message || '已保存固定车牌。');
        await refresh();
        return true;
      }
      message.error(d.message || '没有保存成功');
      return false;
    },
    [message, refresh, setBusyFlag],
  );

  const confirmKonkaDepart = useCallback(
    async (key: string, departed: boolean) => {
      const d = await apiRequest('/api/konka/confirm', { key, departed });
      if (d.ok) message.success(d.message || '已保存。');
      else message.error(d.message || '没有保存成功');
      await refresh();
    },
    [message, refresh],
  );

  const resolveAttempt = useCallback(
    async (platform: PlatformKey, key: string, action: 'mark_sent' | 'allow_retry', attemptId?: number) => {
      const payload: Record<string, unknown> = { action, platform, key };
      if (attemptId) payload.attemptId = attemptId;
      const d = await apiRequest('/api/v2/ledger/resolve-uncertain', payload);
      if (d.ok) message.success(d.message || '已处理');
      else message.error(d.message || '处理失败');
      return !!d.ok;
    },
    [message],
  );

  const resolveUncertain = useCallback(
    async (u: DispatchUnit, action: 'mark_sent' | 'allow_retry') => {
      for (const key of u.keys) {
        await apiRequest('/api/v2/ledger/resolve-uncertain', { action, platform: u.platform, key });
      }
      message.success(action === 'mark_sent' ? '已记为已发' : '已放回可发');
      await refresh();
    },
    [message, refresh],
  );

  // ==================== Maintenance APIs ====================
  const previewRule = useCallback(
    async (body: CustomRuleItem) => {
      setBusyFlag('rule', true);
      const d = await apiRequest<RulePreviewResponse>('/api/v2/rules/preview', body as unknown as Record<string, unknown>);
      setBusyFlag('rule', false);
      if (d.ok) return d;
      message.error(d.message || '预览失败');
      return null;
    },
    [message, setBusyFlag],
  );

  const saveRule = useCallback(
    async (body: CustomRuleItem) => {
      setBusyFlag('rule', true);
      const d = await apiRequest<{ ok: boolean; message?: string; custom?: CustomRuleItem[] }>(
        '/api/v2/rules/save',
        body as unknown as Record<string, unknown>,
      );
      setBusyFlag('rule', false);
      if (d.ok) {
        message.success(d.message || '规则已保存。');
        if (d.custom) setRulesData((prev) => (prev ? { ...prev, custom: d.custom! } : prev));
        await refresh();
        return true;
      }
      message.error(d.message || '保存失败');
      return false;
    },
    [message, refresh, setBusyFlag],
  );

  const deleteRule = useCallback(
    async (id: string | number) => {
      const d = await apiRequest<{ ok: boolean; message?: string; custom?: CustomRuleItem[] }>('/api/v2/rules/delete', { id });
      if (d.ok) {
        message.success(d.message || '已删除。');
        if (d.custom) setRulesData((prev) => (prev ? { ...prev, custom: d.custom! } : prev));
        await refresh();
        return true;
      }
      message.error(d.message || '删除失败');
      return false;
    },
    [message, refresh],
  );

  const reloadRules = useCallback(async () => {
    const d = await apiRequest('/api/v2/rules/reload', {});
    if (d.ok) message.success('已重新读取规则文件。');
    else message.error(d.message || '读取失败');
    await loadRules();
    await refresh();
  }, [loadRules, message, refresh]);

  const saveConfig = useCallback(
    async (body: Record<string, unknown>) => {
      const d = await apiRequest('/api/config', body);
      if (d.ok) {
        message.success(d.message || '已保存。');
        await refresh();
        return true;
      }
      message.error(d.message || '没有保存成功');
      return false;
    },
    [message, refresh],
  );

  const saveHenganConfig = useCallback(
    async (body: Record<string, unknown>) => {
      const d = await apiRequest('/api/hengan/config', body);
      if (d.ok) {
        message.success(d.message || '已保存。');
        await refresh();
        return true;
      }
      message.error(d.message || '没有保存成功');
      return false;
    },
    [message, refresh],
  );

  const runBotCommand = useCallback(
    async (text: string) => {
      setBusyFlag('cmd', true);
      const d = await apiRequest<{ ok?: boolean; reply?: string; message?: string }>('/api/command', { text });
      setBusyFlag('cmd', false);
      return String(d.reply || d.message || '没有内容')
        .replace(/\*\*/g, '')
        .replace(/^> ?/gm, '');
    },
    [setBusyFlag],
  );

  const loginAccount = useCallback(
    async (platform: PlatformKey, key: string, fresh = false) => {
      const payload: Record<string, unknown> = { platform, key };
      if (fresh) payload.fresh = true;
      const d = await apiRequest<{ ok?: boolean; message?: string; accounts?: AccountInfo[] }>('/api/v2/accounts/login', payload);
      if (d.ok) message.info(d.message || (fresh ? '已清缓存并打开空白登录窗口' : '登录窗口已打开'));
      else message.error(d.message || '无法打开登录窗口');
      if (d.accounts) {
        setAccounts(d.accounts);
        watchLogin(d.accounts, () => { refresh(); });
      } else {
        await refresh();
      }
    },
    [message, refresh, watchLogin],
  );

  const renameAccount = useCallback(
    async (platform: PlatformKey, key: string, remark: string) => {
      const d = await apiRequest<{ ok?: boolean; message?: string; accounts?: AccountInfo[] }>('/api/v2/accounts/rename', {
        platform,
        key,
        remark,
      });
      if (d.ok) message.success(d.message || '备注已更新');
      else message.error(d.message || '修改失败');
      if (d.accounts) setAccounts(d.accounts);
      await refresh();
    },
    [message, refresh],
  );

  const checkAccounts = useCallback(
    async (target?: { platform: PlatformKey; key: string }) => {
      const jobId = makeJobId('accounts');
      dismissFinishedJobs();
      setBusyFlag('check', true);
      attachSSE(jobId, target ? '检测账号登录状态…' : '并发检测 7 个账号登录状态（同站串行）…', 'accounts');
      const body: Record<string, unknown> = target ? { platform: target.platform, key: target.key, jobId } : { jobId };
      const d = await apiRequest<{ ok?: boolean; cancelled?: boolean; message?: string; accounts?: AccountInfo[] }>(
        '/api/v2/accounts/check',
        body,
      );
      setBusyFlag('check', false);
      if (d.cancelled) {
        message.info('已中止账号检测。');
      } else if (d.ok) {
        const list = (d.accounts || []).filter((x) => !target || (x.platform === target.platform && x.key === target.key));
        const bad = list.filter((x) => x.status === 'expired' || x.status === 'nologin');
        const txt = `检测完成：${
          bad.length
            ? `${bad.map(accFullName).join('、')}需登录。`
            : list.length === 1
              ? `${accFullName(list[0])}在线。`
              : '全部在线。'
        }`;
        if (bad.length) message.warning(txt);
        else message.success(txt);
      } else {
        message.error(d.message || '检测失败');
      }
      await refresh();
    },
    [attachSSE, dismissFinishedJobs, message, refresh, setBusyFlag],
  );

  const backupLedger = useCallback(async () => {
    const d = await apiRequest<{ ok?: boolean; message?: string; ledger?: { backups?: Array<{ name: string; latest?: boolean }> } }>(
      '/api/v2/ledger/backup',
      {},
    );
    if (d.ok) {
      const snap = (d.ledger?.backups || []).find((x) => !x.latest)?.name || '';
      message.success('已备份。');
      await refresh();
      return { ok: true, snap };
    }
    message.error(d.message || '备份失败');
    return { ok: false };
  }, [message, refresh]);

  const restoreLedger = useCallback(
    async (backup = '') => {
      setBusyFlag('restore', true);
      const d = await apiRequest('/api/v2/ledger/restore', { backup });
      setBusyFlag('restore', false);
      if (d.ok) {
        setSel({});
        setMoved({});
        setOpenId('');
        message.success('发送记录已恢复。请先对照群里核对「已发送」，再去发新车。');
      } else {
        message.error(d.message || '没有恢复成功');
      }
      await refresh();
      return !!d.ok;
    },
    [message, refresh, setBusyFlag],
  );

  const baselineInit = useCallback(
    async (platforms: PlatformKey[]) => {
      setBusyFlag('init', true);
      const b = await apiRequest<{ ok?: boolean; message?: string; ledger?: { backups?: Array<{ name: string; latest?: boolean }> } }>(
        '/api/v2/ledger/backup',
        {},
      );
      if (!b.ok) {
        setBusyFlag('init', false);
        message.error(b.message || '备份没有成功，没有标记任何车');
        return { ok: false };
      }
      const snap = (b.ledger?.backups || []).find((x) => !x.latest)?.name || '';
      const d = await apiRequest<{ ok?: boolean; message?: string }>('/api/v2/ledger/baseline-init', { platforms });
      setBusyFlag('init', false);
      await refresh();
      if (!d.ok) {
        message.error(d.message || '标记失败');
        return { ok: false };
      }
      return { ok: true, snap, message: d.message };
    },
    [message, refresh, setBusyFlag],
  );

  const exportBundle = useCallback(async () => {
    setBusyFlag('bundle', true);
    const d = await apiRequest<{ ok?: boolean; path?: string; message?: string }>('/api/v2/ledger/export-bundle', {});
    setBusyFlag('bundle', false);
    if (d.ok && d.path) {
      message.success(d.message || '迁移包已生成。');
      return d.path;
    }
    message.error(d.message || '打包失败');
    return '';
  }, [message, setBusyFlag]);

  const importHistory = useCallback(
    async (sourcePath: string, dryRun: boolean) => {
      setBusyFlag('imp', true);
      const d = await apiRequest<ImportPreviewResponse>('/api/v2/ledger/import-history', { sourcePath, dryRun });
      setBusyFlag('imp', false);
      if (!d.ok) {
        message.error(d.message || '导入失败');
        return null;
      }
      if (!dryRun) {
        setRulesData(null);
        message.success('导入完成。');
        await refresh();
      }
      return d;
    },
    [message, refresh, setBusyFlag],
  );

  const clearView = useCallback(
    async (platform: PlatformKey) => {
      const d = await apiRequest('/api/v2/clear-view', { platforms: [platform] });
      if (d.ok) {
        if (platform === 'annto') setAnntoState({ empty: true });
        if (platform === 'hengan') setHenganState({ empty: true });
        if (platform === 'konka') setKonkaState({ empty: true });
        clearSelection((overviewRef.current?.units?.[platform] || []).map((u) => u.id));
        setOpenId('');
        message.success('已清空当前展示数据');
      } else {
        message.error(d.message || '清空失败');
      }
      await refresh();
    },
    [clearSelection, message, refresh],
  );

  const openLocalPath = useCallback(
    async (path: string, dirOnly = false) => {
      if (!path) {
        message.warning('没有找到路径。');
        return;
      }
      const d = await apiRequest('/api/v2/open-path', { path, dirOnly });
      if (d.ok) message.success('已在这台电脑上打开。');
      else message.error(d.message || '无法打开该路径');
    },
    [message],
  );

  const syncBgState = useCallback(async () => {
    setBusyFlag('sync', true);
    const bg = !!overviewRef.current?.platformMeta?.annto?.hasBackgroundUpdate;
    const d = bg ? await apiRequest('/api/v2/sync-bg-state', {}) : { ok: true };
    setBusyFlag('sync', false);
    if (d.ok) {
      clearSelection((overviewRef.current?.units?.annto || []).map((u) => u.id));
      setOpenId('');
      message.success('已换成最新结果。');
    } else {
      message.error(d.message || '同步失败');
    }
    await refresh();
  }, [clearSelection, message, refresh, setBusyFlag]);

  const cancelJobs = useCallback(
    async (scope = '') => {
      const d = await apiRequest('/api/v2/progress/cancel', scope ? { scope } : {});
      if (d.ok) message.info(d.message || '已发送中止指令');
      else message.error(d.message || '中止失败');
    },
    [message],
  );

  // ==================== Send Preview & Confirm (All 3 Platforms) ====================
  const openConfirm = useCallback(
    async (source: PlatformKey, picked: DispatchUnit[]) => {
      const st = statesRef.current[source];
      const snapshot = st?.revision || st?.exportedAt || st?.queriedAt || '';
      if (!picked.length) return;
      setBusyFlag('preview', true);
      const d = await apiRequest<{
        ok: boolean;
        message?: string;
        testMode: boolean;
        groups: PreviewGroup[];
        ledgerCorrupt?: boolean;
      }>('/api/v2/send-preview', {
        revision: snapshot,
        items: picked.reduce<Array<{ platform: PlatformKey; key: string }>>(
          (acc, u) => acc.concat(u.keys.map((k) => ({ platform: source, key: k }))),
          [],
        ),
      });
      setBusyFlag('preview', false);
      if (!d.ok) {
        if (d.ledgerCorrupt) refresh();
        message.error(d.message || '无法进入群发预览');
        return;
      }
      const enrichedGroups: PreviewGroup[] = (d.groups || []).map((g) => ({
        ...g,
        cards: (g.cards || []).map((c) => {
          const keys = new Set([c.primaryKey, ...c.keys]);
          const matched = picked.filter((x) => x.keys.some((key) => keys.has(key)));
          const u = matched.find((x) => x.keys.includes(c.primaryKey)) ?? matched[0];
          const unitId = u?.id || '';
          const base = c.text || '';
          return {
            ...c,
            chatId: g.chatId,
            unitId,
            unitIds: matched.map((x) => x.id),
            base,
            merged: c.keys.length > 1,
            text: draftsRef.current[unitId] ? draftsRef.current[unitId].text : base,
            early: c.platform === 'annto' && c.isHeld && c.heldKeys.length > 0 && moved[unitId] === 'early',
            extra: u ? c.keys.filter((k) => !u.keys.includes(k)).length : 0,
            sentAt: u?.sentAt || '',
          };
        }),
      }));
      const defaultTarget = overviewRef.current?.wecom?.personalTargets?.[0]?.id || '';
      setConfirm({
        source,
        snapshot,
        groups: enrichedGroups,
        test: d.testMode,
        ack: false,
        personal: false,
        personalTarget: defaultTarget,
        done: false,
        busy: false,
      });
      go('confirm');
    },
    [go, message, moved, refresh, setBusyFlag],
  );

  const executeSend = useCallback(async () => {
    if (!confirm || confirm.busy || confirm.test) return;
    const cs = confirm.groups.flatMap((g) => g.cards);
    if (!cs.length) return;
    const start = nowStr();
    const jobId = makeJobId('send');
    setConfirm((prev) => (prev ? { ...prev, busy: true } : prev));
    setBusyFlag('send', true);
    attachSSE(jobId, `正在${confirm.personal ? '发送到个人' : '发送到企业微信群'}（${cs.length} 条）…`, 'send');

    const beforeRec = await apiRequest<RecordsResponse>('/api/v2/records');
    const lastId = (beforeRec.attempts || []).reduce((m, a) => Math.max(m, a.id), 0);

    const d = await apiRequest<{
      ok: boolean;
      message?: string;
      ledgerCorrupt?: boolean;
      results?: Array<{ platform: PlatformKey; result: { ok: boolean; message?: string } }>;
    }>('/api/v2/send-confirm', {
      jobId,
      revision: confirm.snapshot,
      ack: confirm.ack,
      items: cs.map((c) => ({
        platform: c.platform,
        keys: c.keys,
        primaryKey: c.primaryKey,
        text: c.text,
        chatId: c.chatId,
        isResend: c.isResend,
        earlyKeys: c.early ? c.heldKeys : [],
      })),
      personal: confirm.personal,
      personalTarget: confirm.personal ? confirm.personalTarget : '',
    });

    const afterRec = await apiRequest<RecordsResponse>('/api/v2/records');
    const newAttempts = (afterRec.attempts || []).filter((a) => a.id > lastId);

    setConfirm((prev) => {
      if (!prev) return prev;
      const nextGroups = prev.groups.map((g) => ({
        ...g,
        cards: g.cards.map((c) => {
          if (prev.personal) {
            const pr = (d.results || []).find((x) => x.platform === c.platform);
            const ok = !!(pr && pr.result.ok);
            return { ...c, out: ok ? ('sent' as const) : ('fail' as const), err: ok ? '' : pr?.result.message || d.message || '' };
          }
          const a = newAttempts
            .filter((y) => y.platform === c.platform && c.keys.includes(y.unit_key))
            .sort((p, q) => q.id - p.id)[0];
          const out =
            a?.status === 'sent'
              ? ('sent' as const)
              : a && (a.status === 'uncertain' || a.status === 'sending')
                ? ('unknown' as const)
                : ('fail' as const);
          return {
            ...c,
            out,
            attempt: a?.id || 0,
            err: out === 'fail' ? a?.error || '没有发送' : '',
          };
        }),
      }));
      const files = prev.personal
        ? []
        : (['annto', 'hengan', 'konka'] as PlatformKey[])
            .map((p) => (afterRec.exports || []).find((e) => e.platform === p && e.exists && e.created_at >= start))
            .filter((e): e is NonNullable<typeof e> => !!e)
            .map((e) => ({ platform: e.platform, file_path: e.file_path }));
      return {
        ...prev,
        groups: nextGroups,
        busy: false,
        done: true,
        files,
        note: d._down ? '发送过程中和操作台断开了，请以群里的实际情况为准。' : d.message || '',
      };
    });
    setBusyFlag('send', false);
    await refresh();
  }, [attachSSE, confirm, refresh, setBusyFlag]);

  const copyText = useCallback(
    (text: string) => {
      if (!navigator.clipboard) {
        message.warning('浏览器不允许复制，请在框里手动选中复制。');
        return;
      }
      navigator.clipboard.writeText(text).then(
        () => message.success('消息已复制。'),
        () => message.warning('浏览器不允许复制，请在框里手动选中复制。'),
      );
    },
    [message],
  );

  const jobs = jobOrder.map((id) => jobMap[id]).filter(Boolean);

  return (
    <AppContext.Provider
      value={{
        view,
        go,
        overview,
        overviewErr,
        anntoState,
        henganState,
        konkaState,
        config,
        meta,
        policy,
        records,
        rulesData,
        accounts,
        pendingBg,
        oldService,
        loading,
        range,
        dirtyRange,
        setDateRange,
        sel,
        clearSelection,
        setSel,
        moved,
        setMoved,
        drafts,
        setDrafts,
        lostDrafts,
        setLostDrafts,
        openId,
        setOpenId,
        autoOpened,
        setAutoOpened,
        pageSize,
        setPageSize,
        lastExport,
        busy,
        pendingAliasCity,
        clearPendingAliasCity,
        jumpNewAlias,
        confirm,
        setConfirm,
        openConfirm,
        executeSend,
        jobs,
        progOpen,
        setProgOpen,
        dismissFinishedJobs,
        cancelJobs,
        refresh,
        queryAnnto,
        queryHengan,
        queryKonka,
        queryInitPlatforms,
        exportPlatform,
        exportAnnto,
        saveDriverPlate,
        confirmKonkaDepart,
        resolveUncertain,
        resolveAttempt,
        loadRules,
        previewRule,
        saveRule,
        deleteRule,
        reloadRules,
        saveConfig,
        saveHenganConfig,
        runBotCommand,
        loginAccount,
        renameAccount,
        checkAccounts,
        backupLedger,
        restoreLedger,
        baselineInit,
        exportBundle,
        importHistory,
        clearView,
        openLocalPath,
        syncBgState,
        triggerLogin: (p, k) => loginAccount(p, k, false),
        copyText,
      }}
    >
      {children}
    </AppContext.Provider>
  );
};

export function useAppStore(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error('useAppStore must be used within AppProvider');
  return ctx;
}
