export type PlatformKey = 'annto' | 'hengan' | 'konka';

export type ViewKey =
  | 'annto'
  | 'hengan'
  | 'konka'
  | 'groups'
  | 'tasks'
  | 'records'
  | 'accounts'
  | 'alias'
  | 'policy'
  | 'bot'
  | 'init'
  | 'data'
  | 'confirm';

export interface UnitLine {
  cp: string;
  status: string;
  ready?: boolean;
  time?: string;
  plate?: string;
  ocr?: string;
  dest?: string;
  address?: string;
  qty?: number;
  openQty?: number;
  volume?: number;
  gross?: number;
  counted?: boolean;
  sentAt?: string;
  account?: string;
  basis?: string;
  driver?: string;
  phone?: string;
  orders?: number;
  category?: string[];
  createdAt?: string;
  warehouses?: string[];
  realQty?: number | null;
  realVolume?: number | null;
}

export interface UnitCheck {
  rule?: string;
  state: 'ok' | 'no' | 'warn';
  title: string;
  detail: string;
}

export interface UnitGroupInfo {
  name: string;
  chatId?: string;
  bound?: boolean;
}

export interface DispatchUnit {
  id: string;
  platform: PlatformKey;
  page: string;
  kind: string;
  code: string;
  label: string;
  reason?: string;
  canSend: boolean;
  canExport: boolean;
  defaultChecked: boolean;
  ack?: '' | 'early' | 'resend';
  keys: string[];
  pendingKeys?: string[];
  plate?: string;
  plateSource?: string;
  transitPlate?: string;
  fixedPlate?: string;
  driver?: string;
  phone?: string;
  site?: string;
  routeSite?: string;
  account?: string;
  accountId?: string;
  base?: string;
  destination?: string;
  address?: string;
  warehouses?: string[];
  customers?: string[];
  orderNos: string[];
  statuses: string[];
  categories?: string[];
  time?: string;
  since?: string;
  createdAt?: string;
  planned?: string;
  sentAt?: string;
  qty?: number;
  openQty?: number;
  volume?: number;
  openVolume?: number;
  gross?: number;
  readyCount: number;
  totalCount: number;
  pendingList?: string[];
  amount?: string;
  group?: UnitGroupInfo;
  message?: string;
  lines: UnitLine[];
  checks: UnitCheck[];
  hasSent?: boolean;
  fallbackName?: boolean;
  manual?: string;
  refetch?: boolean;
  partial?: boolean;
  plateDiff?: boolean;
  driverDiff?: boolean;
  suspect?: boolean;
  manualDeparted?: boolean;
  stale?: boolean;
  region?: string;
  _text?: string;
}

export interface AccountInfo {
  platform: PlatformKey;
  platformLabel?: string;
  key: string;
  name: string;
  defaultName?: string;
  remark?: string;
  status: 'online' | 'expiring' | 'expired' | 'nologin' | string;
  detail?: string;
  loginUser?: string;
  loginAccount?: string;
  duplicateOf?: string;
  loginState?: '' | 'waiting' | 'ok' | 'failed';
  loginMessage?: string;
  checkedAt?: string;
  expireAt?: string;
  scopeText?: string;
}

export interface LedgerBackup {
  name: string;
  mtime: string;
  size: number;
  latest?: boolean;
}

export interface LedgerStatus {
  corrupt: boolean;
  reason?: string;
  dbPath?: string;
  backups?: LedgerBackup[];
}

export interface PlatformMetaItem {
  empty?: boolean;
  exportedAt?: string;
  queriedAt?: string;
  start?: string;
  end?: string;
  hasBackgroundUpdate?: boolean;
  accountErrors?: string[];
  errors?: string[];
  results?: Array<{ ok: boolean; name: string; message: string }>;
}

export interface OverviewItem {
  id: string;
  platform: PlatformKey;
  bucket: string;
  statusTag: string;
  messageText?: string;
  heldReason?: string;
  isResend?: boolean;
  time?: string;
  canSend?: boolean;
  plate?: string;
  accountName?: string;
  site?: string;
  isHeld?: boolean;
}

export interface OverviewResponse {
  ok: boolean;
  message?: string;
  testMode: boolean;
  version?: string;
  now?: string;
  ledger: LedgerStatus;
  accounts: AccountInfo[];
  wecom?: {
    service?: { state?: string };
    personalTargets?: Array<{ id: string; label?: string }>;
  };
  platformMeta: Record<PlatformKey, PlatformMetaItem>;
  items: OverviewItem[];
  units: Record<PlatformKey, DispatchUnit[]>;
}

export interface ScopeResult {
  key?: string;
  id?: string;
  ok: boolean;
  updatedAt?: string;
  message?: string;
}

export interface HenganConfig {
  localExportDir?: string;
  dailyPush: {
    enabled?: boolean;
    times: string[];
    latest?: string;
    timesWarning?: string;
    notifyWhenEmpty?: boolean;
  };
}

export interface PlatformState {
  ok?: boolean;
  empty?: boolean;
  revision?: string;
  exportedAt?: string;
  queriedAt?: string;
  start?: string;
  end?: string;
  narrow?: boolean;
  supportsWorkspace?: boolean;
  supportsAccountQuery?: boolean;
  coverageComplete?: boolean;
  complete?: boolean;
  baseKeys?: string[];
  excelOnlyCount?: number;
  scopeResults?: ScopeResult[];
  accountResults?: ScopeResult[];
  config?: HenganConfig;
}

export interface PolicyRule {
  id: string;
  page: string;
  title: string;
  short: string;
  scope: string;
  why: string;
  card?: boolean;
  params?: Record<string, string | number | boolean>;
}

export interface AnntoAccountSpec {
  key: string;
  name: string;
  sites: string[];
  cities: string[];
}

export interface PolicyResponse {
  ok: boolean;
  rules: PolicyRule[];
  anntoAccounts?: AnntoAccountSpec[];
  driverSites?: string[];
  excelOnlySites?: string[];
}

export interface RouteRule {
  groupName: string;
  platform: string;
  sites: string[];
  words: string;
  chatId: string;
  isDefault: boolean;
  boundAt?: string;
}

export interface ConfigData {
  wecom?: {
    botId?: string;
    hasSecret?: boolean;
    hasWebhook?: boolean;
    allowedUserIds?: string[];
    routes?: RouteRule[];
  };
  dailyPush?: {
    enabled?: boolean;
    mode?: string;
    intervalMinutes?: number;
    time?: string;
    range?: string;
    statusCodes?: string[];
    includePending?: boolean;
    notifyWhenEmpty?: boolean;
  };
  excelOnlySites?: string[];
}

export interface MetaData {
  sites?: Array<string | { name?: string }>;
}

export interface RecordsResponse {
  ok: boolean;
  exportDirs: Record<PlatformKey, string>;
  exports: Array<{
    platform: PlatformKey;
    fileName: string;
    file_path: string;
    txt_path?: string;
    exists: boolean;
    txtExists?: boolean;
    created_at: string;
    summary?: string;
  }>;
  attempts: Array<{
    id: number;
    platform: PlatformKey;
    unit_key: string;
    plate: string;
    group_name: string;
    status: string;
    error?: string;
    created_at: string;
    updated_at?: string;
  }>;
}

export interface CustomRuleItem {
  id?: string | number;
  name: string;
  city: string;
  scope: string;
  any_kw: string;
  all_kw: string;
  recv_kw: string;
  enabled?: boolean;
  note?: string;
}

export interface BuiltinRuleSample {
  city?: string;
  any?: string[];
  name: string;
}

export interface RulesResponse {
  ok: boolean;
  custom: CustomRuleItem[];
  builtinCounts?: { wuhu?: number; hub?: number; ac?: number; bingxi?: number };
  builtinSample?: BuiltinRuleSample[];
}

export interface RulePreviewResponse {
  ok: boolean;
  message?: string;
  affectedCount: number;
  affected: Array<{ plate: string; before: string; after: string; addr: string }>;
}

export interface ImportStat {
  incoming: number;
  added: number | null;
  updated: number;
}

export interface ImportPreviewResponse {
  ok: boolean;
  message?: string;
  dryRun?: boolean;
  annto: ImportStat;
  hengan: ImportStat;
  konka?: ImportStat;
  driverFix: ImportStat;
  customRules: ImportStat;
}

export interface PreviewCard {
  platform: PlatformKey;
  primaryKey: string;
  keys: string[];
  plate: string;
  site: string;
  text: string;
  isResend: boolean;
  isHeld: boolean;
  isUnverified?: boolean;
  isUncertain: boolean;
  heldKeys: string[];
  heldReason?: string;
  edited?: boolean;
  chatId?: string;
  unitId?: string;
  unitIds?: string[];
  base?: string;
  merged?: boolean;
  early?: boolean;
  extra?: number;
  sentAt?: string;
  out?: 'sent' | 'unknown' | 'back' | 'fail';
  attempt?: number;
  err?: string;
}

export interface PreviewGroup {
  groupName: string;
  chatId: string;
  routeWarn?: string;
  cards: PreviewCard[];
}

export interface ProgressJob {
  jobId: string;
  scope: string;
  title: string;
  status: 'running' | 'done' | 'failed' | 'cancelled';
  pct: number;
  step?: string;
  logs?: Array<{ ts: string; msg: string }>;
  elapsedSec?: number;
  cancellable?: boolean;
  extra?: { accounts?: AccountInfo[] };
  _clientAt?: number;
}

export interface DraftRecord {
  base: string;
  text: string;
}

export interface SitePoolItem {
  key: string;
  label: string;
  full: string;
}

export interface SimEntry {
  unit: DispatchUnit;
  via: 'match' | 'default' | 'none';
  text: string;
  bucket: 'ready' | 'held' | 'sent';
}

export interface SimGroup {
  index: number;
  groupName: string;
  platform: string;
  bound: boolean;
  isDefault: boolean;
  items: SimEntry[];
  readyCount: number;
  heldCount: number;
  sentCount: number;
}

export interface SimResult {
  groups: SimGroup[];
  unmatched: SimEntry[];
}
