import React, { useEffect, useState } from 'react';
import { App as AntdApp, Button, Input, Spin } from 'antd';
import { DatabaseOutlined, DeleteOutlined, FolderOpenOutlined, ImportOutlined, SaveOutlined } from '@ant-design/icons';
import { fmtNum } from '../core/format';
import { useAppStore } from '../store/AppContext';
import type { ImportPreviewResponse, PlatformKey } from '../types/api';
import { PageHead, SectionHead } from '../components/MaintUI';

const PLAT: Record<PlatformKey, string> = { annto: '安得', hengan: '恒安', konka: '敏思达' };

function fmtSize(n?: number): string {
  const bytes = Number(n || 0);
  return bytes > 1048576 ? `${fmtNum(bytes / 1048576, 1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export const DataPage: React.FC = () => {
  const { modal, message } = AntdApp.useApp();
  const {
    overview,
    overviewErr,
    records,
    henganState,
    busy,
    backupLedger,
    restoreLedger,
    exportBundle,
    importHistory,
    saveHenganConfig,
    clearView,
    openLocalPath,
  } = useAppStore();

  const [bundlePath, setBundlePath] = useState('');
  const [impPath, setImpPath] = useState('');
  const [impResult, setImpResult] = useState<ImportPreviewResponse | null>(null);
  const [hgDir, setHgDir] = useState('');
  const [savingDir, setSavingDir] = useState(false);

  useEffect(() => {
    if (henganState?.config?.localExportDir != null) {
      setHgDir(henganState.config.localExportDir);
    }
  }, [henganState?.config?.localExportDir]);

  const ledger = overview?.ledger;
  if (!ledger) {
    return (
      <>
        <PageHead title="备份与迁移" sub="备份或恢复发送记录，换机时可一并迁移仓库简称规则。" />
        {overviewErr ? (
          <p className="scard blank">{overviewErr}</p>
        ) : (
          <div style={{ padding: '48px 0', textAlign: 'center' }}>
            <Spin />
          </div>
        )}
      </>
    );
  }

  const backups = ledger.backups || [];
  const hc = henganState?.config;

  const handleRestore = (name: string) => {
    if (ledger.corrupt) {
      restoreLedger(name);
      return;
    }
    modal.confirm({
      title: '恢复此备份？',
      content: '这份备份之后发过的车会变回「没发过」，可能会被重发。现在的发送记录是好的，一般不需要恢复。',
      okText: '恢复',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => restoreLedger(name),
    });
  };

  const handleImport = async (dryRun: boolean) => {
    const clean = impPath.trim().replace(/^"|"$/g, '');
    if (!clean) {
      message.warning('先填迁移包或文件夹的完整路径。');
      return;
    }
    const res = await importHistory(clean, dryRun);
    setImpResult(res);
  };

  const handleClear = (p: PlatformKey) => {
    modal.confirm({
      title: `清空${PLAT[p]}的当前展示数据？`,
      content: '仅清空页面上的本次查询缓存，让列表回到初始空状态。不会删除发送记录、已导出 Excel 或账号登录状态。',
      okText: '清空展示数据',
      cancelText: '取消',
      onOk: () => clearView(p),
    });
  };

  const impRows = impResult
    ? [
        ['安得发送记录', impResult.annto] as const,
        ['恒安发送记录', impResult.hengan] as const,
        ...(impResult.konka ? [['敏思达发送记录', impResult.konka] as const] : []),
        ['司机固定车号', impResult.driverFix] as const,
      ]
    : [];

  return (
    <>
      <PageHead title="备份与迁移" sub="备份或恢复发送记录，换机时可一并迁移仓库简称规则。" />

      <div className="two-col">
        <section className="scard">
          <SectionHead
            icon={<DatabaseOutlined />}
            title="发送记录备份"
            sub="更新前自动备份，保留最近 8 份"
            actions={
              <Button disabled={ledger.corrupt} onClick={() => backupLedger()}>
                立即备份
              </Button>
            }
          />
          {backups.length ? (
            <div className="scroll" data-scr="bkBox">
              <div className="tw" data-scr="bk">
                <table className="t" style={{ minWidth: 480 }}>
                  <thead>
                    <tr>
                      <th scope="col" style={{ width: '30%' }}>备份时间</th>
                      <th scope="col" style={{ width: '36%' }}>文件</th>
                      <th scope="col" style={{ width: '14%' }}>大小</th>
                      <th scope="col" style={{ width: '20%' }}>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {backups.map((b) => (
                      <tr key={b.name}>
                        <td className="w">
                          {b.mtime}
                          {b.latest ? <span className="s ok-t"> 最新</span> : null}
                        </td>
                        <td>{b.name}</td>
                        <td>{fmtSize(b.size)}</td>
                        <td>
                          <Button type="link" size="small" style={{ padding: 0 }} onClick={() => handleRestore(b.name)}>
                            恢复此备份
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : (
            <p className="blank">还没有备份。</p>
          )}
        </section>

        <section className="scard">
          <SectionHead icon={<FolderOpenOutlined />} title="换机迁移" sub="不含密码与密钥" />
          <div className="sec-body">
            <div className="row">
              <Button
                type="primary"
                disabled={!!busy.bundle || ledger.corrupt}
                loading={!!busy.bundle}
                onClick={async () => {
                  const p = await exportBundle();
                  if (p) setBundlePath(p);
                }}
              >
                {busy.bundle ? '打包中…' : '打包本机记录'}
              </Button>
              {bundlePath ? (
                <>
                  <span className="brk s">已生成：{bundlePath}</span>
                  <Button type="link" size="small" style={{ padding: 0 }} onClick={() => openLocalPath(bundlePath, true)}>
                    打开所在目录
                  </Button>
                </>
              ) : null}
            </div>

            <div className="fd">
              <label htmlFor="f-imp">导入迁移包或历史目录</label>
              <Input
                id="f-imp"
                placeholder="迁移包 .zip，或同事电脑上的 .cache 文件夹，填完整路径"
                value={impPath}
                onChange={(e) => setImpPath(e.target.value)}
              />
            </div>

            <div>
              <Button
                icon={<ImportOutlined />}
                disabled={!!busy.imp || ledger.corrupt}
                loading={!!busy.imp}
                onClick={() => handleImport(true)}
              >
                {busy.imp ? '读取中…' : '预览导入结果'}
              </Button>
            </div>

            {impResult ? (
              <>
                <div className="inner">
                  <div className="tw">
                    <table className="t" style={{ minWidth: 420 }}>
                      <thead>
                        <tr>
                          <th scope="col" style={{ width: '34%' }}>类别</th>
                          <th scope="col" className="n" style={{ width: '22%' }}>包里有</th>
                          <th scope="col" className="n" style={{ width: '22%' }}>新增</th>
                          <th scope="col" className="n" style={{ width: '22%' }}>更新</th>
                        </tr>
                      </thead>
                      <tbody>
                        {impRows.map(([lbl, stat]) => (
                          <tr key={lbl}>
                            <td>{lbl}</td>
                            <td className="n">{stat.incoming}</td>
                            <td className="n">{stat.added}</td>
                            <td className="n">{stat.updated}</td>
                          </tr>
                        ))}
                        <tr>
                          <td>简称规则</td>
                          <td className="n">{impResult.customRules.incoming}</td>
                          <td className="n">
                            {impResult.customRules.added == null ? '导入时去重' : impResult.customRules.added}
                          </td>
                          <td className="n">0</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </div>
                {impResult.dryRun ? (
                  <div className="row">
                    <Button type="primary" disabled={!!busy.imp} loading={!!busy.imp} onClick={() => handleImport(false)}>
                      确认导入
                    </Button>
                    <span className="s">只会合并，不会冲掉这台电脑已有的记录；导入前会自动备份。</span>
                  </div>
                ) : (
                  <div className="init-done">{impResult.message}</div>
                )}
              </>
            ) : null}
          </div>
        </section>
      </div>

      <section className="scard">
        <SectionHead icon={<FolderOpenOutlined />} title="Excel 导出目录" />
        <div className="dir-list">
          {(['annto', 'hengan', 'konka'] as PlatformKey[]).map((p) => {
            const canEdit = p === 'hengan' && !!hc;
            return (
              <div key={p} className="dir-row">
                {canEdit ? <label htmlFor="f-hgDir">恒安</label> : <b>{PLAT[p]}</b>}
                {canEdit ? (
                  <>
                    <Input id="f-hgDir" value={hgDir} onChange={(e) => setHgDir(e.target.value)} />
                    <Button
                      icon={<SaveOutlined />}
                      loading={savingDir}
                      onClick={async () => {
                        setSavingDir(true);
                        await saveHenganConfig({ localExportDir: hgDir.trim() });
                        setSavingDir(false);
                      }}
                    >
                      保存目录
                    </Button>
                  </>
                ) : (
                  <>
                    <span className="brk">{records?.exportDirs?.[p] || '-'}</span>
                    <span className="s">
                      {p === 'annto'
                        ? '在 config.json 修改 localExportDir 后重启'
                        : p === 'konka'
                          ? '跟随安得目录下的「康佳新飞」子目录'
                          : '当前不可编辑'}
                    </span>
                  </>
                )}
              </div>
            );
          })}
        </div>
      </section>

      <section className="scard cleanup">
        <SectionHead
          icon={<DeleteOutlined />}
          title="清空页面缓存"
          sub="仅清除当前查询结果，保留发送记录、Excel 和登录状态"
          actions={
            <>
              {(['annto', 'hengan', 'konka'] as PlatformKey[]).map((p) => (
                <Button key={p} danger disabled={!!busy.query} onClick={() => handleClear(p)}>
                  清空{PLAT[p]}数据
                </Button>
              ))}
            </>
          }
        />
      </section>
    </>
  );
};
