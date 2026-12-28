import React, { useState } from 'react';
import { App as AntdApp, Button, Input, Modal, Spin } from 'antd';
import { CheckCircleOutlined, StopOutlined, TeamOutlined } from '@ant-design/icons';
import { mdhm } from '../core/format';
import { useAppStore } from '../store/AppContext';
import type { AccountInfo } from '../types/api';
import { PageHead, SectionHead } from '../components/MaintUI';

const PLAT: Record<string, string> = { annto: '安得', hengan: '恒安', konka: '敏思达' };
const ST: Record<string, [string, string]> = {
  online: ['sent', '在线'],
  expiring: ['check', '即将过期'],
  expired: ['red', '已过期'],
  nologin: ['red', '未登录'],
};

function needLogin(a: AccountInfo): boolean {
  return a.status === 'expired' || a.status === 'nologin';
}

export const AccountsPage: React.FC = () => {
  const { modal } = AntdApp.useApp();
  const { accounts, loading, busy, checkAccounts, cancelJobs, loginAccount, renameAccount } = useAppStore();

  const [renameTarget, setRenameTarget] = useState<AccountInfo | null>(null);
  const [remarkVal, setRemarkVal] = useState('');

  const nOn = accounts.filter((a) => a.status === 'online').length;
  const nExp = accounts.filter((a) => a.status === 'expiring').length;
  const nBad = accounts.filter(needLogin).length;

  const handleFreshLogin = (a: AccountInfo) => {
    modal.confirm({
      title: '清缓存换号登录？',
      content: '这只会清除这一个账号的独立浏览器登录缓存并重新弹出空白登录页，不会影响另外 6 个账号。',
      okText: '清缓存并登录',
      cancelText: '取消',
      onOk: () => loginAccount(a.platform, a.key, true),
    });
  };

  return (
    <>
      <PageHead
        title="账号管理"
        sub="每个账号使用独立登录环境。换号只清除当前账号的登录缓存。"
        actions={
          <>
            <Button
              type="primary"
              icon={<CheckCircleOutlined />}
              disabled={!!busy.check}
              loading={!!busy.check}
              onClick={() => checkAccounts()}
            >
              {busy.check ? '正在检测…' : '检测全部账号'}
            </Button>
            {busy.check ? (
              <Button danger type="primary" icon={<StopOutlined />} onClick={() => cancelJobs('accounts')}>
                中止检测
              </Button>
            ) : null}
          </>
        }
      />

      {loading && !accounts.length ? (
        <div style={{ padding: '48px 0', textAlign: 'center' }}>
          <Spin />
        </div>
      ) : (
        <section className="scard">
          <SectionHead
            icon={<TeamOutlined />}
            title="平台账号"
            actions={
              <div className="summary">
                <span>共 {accounts.length} 个</span>
                <span>在线 {nOn}</span>
                {nExp ? <strong className="warn-t">{nExp} 个即将过期</strong> : null}
                {nBad ? <strong className="bad-t">{nBad} 个需要登录</strong> : null}
              </div>
            }
          />
          <div className="tw" data-scr="acc">
            <table className="t" style={{ minWidth: 900 }}>
              <thead>
                <tr>
                  <th scope="col" style={{ width: '9%' }}>平台</th>
                  <th scope="col" style={{ width: '23%' }}>账号与范围</th>
                  <th scope="col" style={{ width: '10%' }}>状态</th>
                  <th scope="col" style={{ width: '30%' }}>登录信息</th>
                  <th scope="col" style={{ width: '28%' }}>操作</th>
                </tr>
              </thead>
              <tbody>
                {accounts.map((a) => {
                  const s = ST[a.status] || ['', a.status];
                  const waiting = a.loginState === 'waiting';
                  let rawDetail = waiting
                    ? a.loginMessage || '等你在弹出的窗口里登录'
                    : a.loginState === 'failed'
                      ? a.loginMessage || ''
                      : a.detail || '';
                  if (!waiting && a.status === 'online' && /尚未登录/.test(rawDetail)) rawDetail = '在线';
                  let cleanDetail = a.loginUser
                    ? String(rawDetail)
                        .replace(`已登录：${a.loginUser} · `, '')
                        .replace(`已登录：${a.loginUser}`, '')
                    : rawDetail;
                  if (!waiting && cleanDetail === s[1]) cleanDetail = '';
                  const expireMeta = a.expireAt
                    ? `到期 ${mdhm(a.expireAt)}`
                    : a.status === 'online'
                      ? '平台未提供到期时间'
                      : '';
                  const attention = needLogin(a) || a.status === 'expiring';

                  return (
                    <tr key={`${a.platform}:${a.key}`} className={needLogin(a) ? 'row-err' : undefined}>
                      <td>{a.platformLabel || PLAT[a.platform] || a.platform}</td>
                      <td>
                        <b>{a.name}</b>
                        {a.remark && a.defaultName && a.remark !== a.defaultName ? (
                          <span className="s"> ({a.defaultName})</span>
                        ) : null}
                        {a.scopeText && a.scopeText !== a.name ? <div className="s">{a.scopeText}</div> : null}
                      </td>
                      <td>
                        <span className={`status st ${s[0]}`}>{s[1]}</span>
                      </td>
                      <td className={waiting || a.duplicateOf ? 'warn-t' : undefined}>
                        {a.loginUser ? <div className="acc-who">登录人：{a.loginUser}</div> : null}
                        {cleanDetail}
                        <div className="s">
                          {[a.checkedAt ? `上次检测 ${mdhm(a.checkedAt)}` : '', expireMeta].filter(Boolean).join(' · ')}
                        </div>
                      </td>
                      <td>
                        <div className="account-actions">
                          <Button
                            size="small"
                            type={attention ? 'primary' : 'default'}
                            disabled={waiting}
                            onClick={() => loginAccount(a.platform, a.key, false)}
                          >
                            {waiting ? '等待登录' : needLogin(a) ? '登录' : '重新登录'}
                          </Button>
                          <Button
                            size="small"
                            type="link"
                            style={{ paddingInline: 2 }}
                            disabled={!!busy.check}
                            onClick={() => checkAccounts({ platform: a.platform, key: a.key })}
                          >
                            检测
                          </Button>
                          <span className="act-sep" aria-hidden="true">|</span>
                          <Button
                            size="small"
                            type="link"
                            style={{ paddingInline: 2 }}
                            onClick={() => {
                              setRenameTarget(a);
                              setRemarkVal(a.remark || a.name || '');
                            }}
                          >
                            改备注
                          </Button>
                          <span className="act-sep" aria-hidden="true">|</span>
                          <Button
                            size="small"
                            type="link"
                            style={{ paddingInline: 2 }}
                            disabled={waiting}
                            title="清除此账号登录缓存后再登录"
                            onClick={() => handleFreshLogin(a)}
                          >
                            换号
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <Modal
        open={!!renameTarget}
        title="修改账号备注名"
        okText="保存"
        cancelText="取消"
        onCancel={() => setRenameTarget(null)}
        onOk={async () => {
          if (!renameTarget) return;
          await renameAccount(renameTarget.platform, renameTarget.key, remarkVal.trim());
          setRenameTarget(null);
        }}
      >
        <p className="s" style={{ marginBottom: 10 }}>
          请输入该账号的自定义备注名（如「无锡智链」「山东基地」；留空则恢复默认名）：
        </p>
        <Input
          value={remarkVal}
          placeholder="自定义备注名"
          onChange={(e) => setRemarkVal(e.target.value)}
          onPressEnter={async () => {
            if (!renameTarget) return;
            await renameAccount(renameTarget.platform, renameTarget.key, remarkVal.trim());
            setRenameTarget(null);
          }}
        />
      </Modal>
    </>
  );
};
