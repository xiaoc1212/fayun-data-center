import React, { useEffect } from 'react';
import { Alert, Button } from 'antd';
import {
  ApartmentOutlined,
  ClockCircleOutlined,
  DatabaseOutlined,
  FileTextOutlined,
  FlagOutlined,
  HddOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  TagOutlined,
  TeamOutlined,
} from '@ant-design/icons';
import { useAppStore } from '../store/AppContext';
import { hm, mdhm } from '../core/format';
import type { AccountInfo, PlatformKey, ViewKey } from '../types/api';
import { ProgressDock } from './ProgressDock';

interface NavMeta {
  key: ViewKey;
  label: string;
  sub?: string;
  domain?: string;
  icon?: React.ReactNode;
}

const PLATFORM_NAVS: NavMeta[] = [
  { key: 'annto', label: '安得', sub: '数字化运营平台', domain: '数字化运营平台 · el.annto.com', icon: <HddOutlined /> },
  { key: 'hengan', label: '恒安', sub: '恒快发', domain: '恒快发 · hkf.hengan.com', icon: <HddOutlined /> },
  { key: 'konka', label: '敏思达', sub: '康佳 / 新飞', domain: '康佳 / 新飞 · tms.konka.com', icon: <HddOutlined /> },
];

const TASK_NAVS: NavMeta[] = [
  { key: 'groups', label: '分群与模拟', icon: <ApartmentOutlined /> },
  { key: 'tasks', label: '自动任务', icon: <ClockCircleOutlined /> },
  { key: 'records', label: '操作记录', icon: <FileTextOutlined /> },
];

const CONFIG_NAVS: NavMeta[] = [
  { key: 'accounts', label: '账号管理', icon: <TeamOutlined /> },
  { key: 'alias', label: '仓库简称', icon: <TagOutlined /> },
  { key: 'policy', label: '业务规则', icon: <SafetyCertificateOutlined /> },
  { key: 'bot', label: '机器人与口令', icon: <RobotOutlined /> },
  { key: 'init', label: '首次接管', icon: <FlagOutlined /> },
  { key: 'data', label: '备份与迁移', icon: <DatabaseOutlined /> },
];

const VIEW_TITLES: Record<ViewKey, string> = {
  annto: '安得 · 数字化运营平台',
  hengan: '恒安 · 恒快发',
  konka: '敏思达 · 康佳 / 新飞',
  groups: '分群与模拟',
  tasks: '自动任务',
  records: '操作记录',
  accounts: '账号管理',
  alias: '仓库简称',
  policy: '业务规则',
  bot: '机器人与口令',
  init: '首次接管',
  data: '备份与迁移',
  confirm: '群发预览',
};

function needLogin(a: AccountInfo): boolean {
  return a.status === 'expired' || a.status === 'nologin';
}

export const AppShell: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { view, go, overview, accounts, pendingBg, busy, confirm, syncBgState, restoreLedger, refresh } = useAppStore();

  const currentNav: ViewKey = view === 'confirm' && confirm ? confirm.source : view;
  const isBoardView = view === 'annto' || view === 'hengan' || view === 'konka';

  useEffect(() => {
    document.title = `${VIEW_TITLES[view] || '发运数据中心'} · 发运数据中心`;
  }, [view]);

  const platformBadge = (p: PlatformKey): string => {
    const list = accounts.filter((a) => a.platform === p);
    if (list.some(needLogin)) return '需登录';
    if (list.some((a) => a.status === 'expiring')) return '即将过期';
    return '';
  };

  const allBad = accounts.filter(needLogin).length;
  const allExp = accounts.filter((a) => a.status === 'expiring').length;
  const accBadge = allBad ? `${allBad}待登录` : allExp ? `${allExp}将过期` : '';

  const corrupt = !!overview?.ledger?.corrupt;
  const latestBackup = overview?.ledger?.backups?.[0];
  const hasBgUpdate = pendingBg || !!overview?.platformMeta?.annto?.hasBackgroundUpdate;

  return (
    <div className="app">
      <nav className="nav" aria-label="主导航">
        <div className="brand">
          <div className="brand-badge" aria-hidden="true">
            <svg width="18" height="18" viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round">
              <path d="M3 8h16v14H3zM19 13h6l4 5v4H19M5 13h9M5 17h6" />
              <circle cx="9" cy="24" r="2.6" fill="currentColor" />
              <circle cx="24" cy="24" r="2.6" fill="currentColor" />
            </svg>
          </div>
          <div className="brand-text">
            <b>发运数据中心</b>
            <small>企业发运工作台</small>
          </div>
        </div>

        <div className="nav-links">
          <div className="sec first">
            <span>数据平台</span>
          </div>
          {PLATFORM_NAVS.map((item) => {
            const badge = platformBadge(item.key as PlatformKey);
            return (
              <button
                key={item.key}
                type="button"
                className={`nv site plat-${item.key}`}
                data-v={item.key}
                title={item.domain}
                aria-current={currentNav === item.key ? 'page' : undefined}
                onClick={() => go(item.key)}
              >
                <span className="ic plat-ic">{item.icon}</span>
                <span className="nv-lbl">
                  <b>{item.label}</b>
                </span>
                {badge ? <span className="pill">{badge}</span> : null}
              </button>
            );
          })}

          <div className="sec">
            <span>发群与任务</span>
          </div>
          {TASK_NAVS.map((item) => (
            <button
              key={item.key}
              type="button"
              className="nv"
              data-v={item.key}
              aria-current={currentNav === item.key ? 'page' : undefined}
              onClick={() => go(item.key)}
            >
              <span className="ic">{item.icon}</span>
              <span className="nv-lbl">{item.label}</span>
            </button>
          ))}

          <div className="sec">
            <span>配置与维护</span>
          </div>
          {CONFIG_NAVS.map((item) => (
            <button
              key={item.key}
              type="button"
              className="nv"
              data-v={item.key}
              aria-current={currentNav === item.key ? 'page' : undefined}
              onClick={() => go(item.key)}
            >
              <span className="ic">{item.icon}</span>
              <span className="nv-lbl">{item.label}</span>
              {item.key === 'accounts' && accBadge ? <span className="pill">{accBadge}</span> : null}
            </button>
          ))}
        </div>

        {overview ? (
          <div className={`mode${overview.testMode ? '' : ' live'}`} id="modeBox">
            <span className="mode-dot" aria-hidden="true" />
            <div>
              <b>{overview.testMode ? '测试模式' : '正式模式'}</b>
              <small>{overview.testMode ? '不会往群里发消息' : '确认后会发到群里'}</small>
            </div>
          </div>
        ) : null}
      </nav>

      <main className="main">
        <div id="banners">
          {corrupt ? (
            <Alert
              type="error"
              showIcon
              message={<b>发送记录读不出来，已停止发送</b>}
              description={
                <div>
                  <div>现在分不清哪些车发过，所以手动发送、定时推送和群口令都停了。获取和查看不受影响。</div>
                  <div>
                    {latestBackup?.mtime
                      ? `最近一份备份是 ${mdhm(latestBackup.mtime)}，每次更新发送记录前自动备份。`
                      : '没有找到备份，先不要发送。'}
                  </div>
                </div>
              }
              action={
                <div className="row">
                  <Button
                    type="primary"
                    danger
                    size="small"
                    disabled={!latestBackup || !!busy.restore}
                    loading={!!busy.restore}
                    onClick={() => restoreLedger('')}
                  >
                    {latestBackup ? `用 ${hm(latestBackup.mtime)} 的备份恢复` : '没有备份可用'}
                  </Button>
                  <Button size="small" onClick={() => refresh()}>
                    再读一次
                  </Button>
                </div>
              }
            />
          ) : null}

          {hasBgUpdate ? (
            <Alert
              type="info"
              showIcon
              message={
                <span>
                  <b>后台有新的获取结果。</b> 现在的列表没有动，点「同步最新结果」再更新。
                </span>
              }
              action={
                <Button
                  size="small"
                  type="primary"
                  ghost
                  disabled={!!busy.sync || view === 'confirm'}
                  loading={!!busy.sync}
                  onClick={syncBgState}
                >
                  同步最新结果
                </Button>
              }
            />
          ) : null}
        </div>

        <ProgressDock />

        <div id="page" data-view={view} className={isBoardView ? '' : 'management'}>
          {children}
        </div>
      </main>
    </div>
  );
};
