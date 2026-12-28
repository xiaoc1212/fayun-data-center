import React, { useMemo, useState } from 'react';
import { Button, Select, Spin } from 'antd';
import { FileExcelOutlined, FolderOpenOutlined, ReloadOutlined, SendOutlined } from '@ant-design/icons';
import { mdhm } from '../core/format';
import { useAppStore } from '../store/AppContext';
import type { PlatformKey } from '../types/api';
import { ChoicesTabs, PageHead, SectionHead } from '../components/MaintUI';

const PLAT: Record<string, string> = { annto: '安得', hengan: '恒安', konka: '敏思达' };
const OUT: Record<string, [string, string]> = {
  sent: ['sent', '已发送'],
  failed: ['red', '发送失败'],
  uncertain: ['check', '结果不明'],
  sending: ['', '发送中'],
  confirmed_sent: ['sent', '人工标为已发'],
  confirmed_retry: ['', '已放回可发'],
};

export const RecordsPage: React.FC = () => {
  const { overview, records, pageSize, setPageSize, refresh, resolveAttempt, openLocalPath } = useAppStore();
  const [logFilter, setLogFilter] = useState<'all' | 'uncertain' | 'failed'>('all');
  const [logPage, setLogPage] = useState(1);
  const [xlsPage, setXlsPage] = useState(1);

  const attempts = records?.attempts || [];
  const exportsList = records?.exports || [];

  const filteredLogs = useMemo(
    () => attempts.filter((a) => logFilter === 'all' || a.status === logFilter),
    [attempts, logFilter],
  );

  const slicePage = <T,>(list: T[], curPage: number) => {
    const total = list.length;
    if (!pageSize || pageSize <= 0) {
      return { rows: list, total, page: 1, pages: 1, start: total ? 1 : 0, end: total };
    }
    const pages = Math.max(1, Math.ceil(total / pageSize));
    const p = Math.max(1, Math.min(pages, curPage));
    const s = (p - 1) * pageSize;
    const e = Math.min(total, s + pageSize);
    return { rows: list.slice(s, e), total, page: p, pages, start: total ? s + 1 : 0, end: e };
  };

  const pgLog = slicePage(filteredLogs, logPage);
  const pgXls = slicePage(exportsList, xlsPage);

  if (!records) {
    return (
      <>
        <PageHead
          title="操作记录"
          sub="核对发送结果，查找已导出的 Excel 文件。"
          actions={
            <Button icon={<ReloadOutlined />} onClick={() => refresh()}>
              刷新记录
            </Button>
          }
        />
        <div style={{ padding: '48px 0', textAlign: 'center' }}>
          <Spin />
        </div>
      </>
    );
  }

  const corrupt = !!overview?.ledger?.corrupt;
  const latestExport = exportsList.find((e) => e.exists);
  const uncertainCnt = attempts.filter((a) => a.status === 'uncertain').length;
  const failedCnt = attempts.filter((a) => a.status === 'failed').length;

  const renderPager = (pg: ReturnType<typeof slicePage>, onGo: (p: number) => void) => {
    if (!pg.total) return null;
    return (
      <div className="pager">
        <div className="row">
          <span className="s">
            当前显示第 <b>{pg.start}–{pg.end}</b> 条，共 <b>{pg.total}</b> 条
          </span>
          <Select
            size="small"
            aria-label="每页显示条数"
            value={pageSize}
            style={{ width: 106 }}
            onChange={(val) => {
              setPageSize(val);
              setLogPage(1);
              setXlsPage(1);
            }}
            options={[
              { value: 20, label: '20 条/页' },
              { value: 50, label: '50 条/页' },
              { value: 100, label: '100 条/页' },
              { value: 0, label: '全部显示' },
            ]}
          />
        </div>
        {pg.pages > 1 ? (
          <div className="row">
            <Button size="small" disabled={pg.page <= 1} onClick={() => onGo(1)}>
              首页
            </Button>
            <Button size="small" disabled={pg.page <= 1} onClick={() => onGo(pg.page - 1)}>
              上一页
            </Button>
            <span style={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums', padding: '0 4px' }}>
              第 {pg.page} / {pg.pages} 页
            </span>
            <Button size="small" disabled={pg.page >= pg.pages} onClick={() => onGo(pg.page + 1)}>
              下一页
            </Button>
            <Button size="small" disabled={pg.page >= pg.pages} onClick={() => onGo(pg.pages)}>
              末页
            </Button>
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <>
      <PageHead
        title="操作记录"
        sub="核对发送结果，查找已导出的 Excel 文件。"
        actions={
          <Button icon={<ReloadOutlined />} onClick={() => refresh()}>
            刷新记录
          </Button>
        }
      />

      <section className="scard">
        <SectionHead icon={<SendOutlined />} title="发送记录" sub="最近 80 条，每车一条" />
        <ChoicesTabs
          actionName="logFilter"
          label="发送结果"
          current={logFilter}
          options={[
            { value: 'all', label: '全部', count: attempts.length },
            { value: 'uncertain', label: '待核对', count: uncertainCnt, attention: true },
            { value: 'failed', label: '发送失败', count: failedCnt },
          ]}
          onChange={(v) => {
            setLogFilter(v as 'all' | 'uncertain' | 'failed');
            setLogPage(1);
          }}
        />
        {pgLog.rows.length ? (
          <>
            <div className="tw" data-scr="log">
              <table className="t" style={{ minWidth: 900 }}>
                <thead>
                  <tr>
                    <th scope="col" style={{ width: '12%' }}>时间</th>
                    <th scope="col" style={{ width: '9%' }}>平台</th>
                    <th scope="col" style={{ width: '11%' }}>车牌</th>
                    <th scope="col" style={{ width: '14%' }}>目标群</th>
                    <th scope="col" style={{ width: '12%' }}>结果</th>
                    <th scope="col" style={{ width: '42%' }}>说明与操作</th>
                  </tr>
                </thead>
                <tbody>
                  {pgLog.rows.map((a) => {
                    const o = OUT[a.status] || ['', a.status];
                    return (
                      <tr key={a.id} className={a.status === 'uncertain' ? 'row-attn' : undefined}>
                        <td className="w">{mdhm(a.updated_at || a.created_at)}</td>
                        <td>{PLAT[a.platform] || a.platform}</td>
                        <td className="pl">{a.plate}</td>
                        <td>{a.group_name}</td>
                        <td>
                          <span className={`status st ${o[0]}`}>{o[1]}</span>
                        </td>
                        <td>
                          {a.status === 'uncertain' ? (
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                              <span className="warn-t">请先核对群内是否已有这辆车的消息。</span>
                              <div className="row">
                                <Button
                                  size="small"
                                  data-a="logGot"
                                  data-v={String(a.id)}
                                  onClick={async () => {
                                    await resolveAttempt(a.platform, a.unit_key, 'mark_sent', a.id);
                                    refresh();
                                  }}
                                >
                                  群里有，记为已发
                                </Button>
                                <Button
                                  size="small"
                                  onClick={async () => {
                                    await resolveAttempt(a.platform, a.unit_key, 'allow_retry', a.id);
                                    refresh();
                                  }}
                                >
                                  群里没有，允许重发
                                </Button>
                              </div>
                            </div>
                          ) : (
                            a.error || ''
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {renderPager(pgLog, setLogPage)}
          </>
        ) : (
          <p className="blank">
            {corrupt ? '发送记录恢复后再看。' : logFilter === 'all' ? '还没有发送记录。' : '当前筛选下没有记录。'}
          </p>
        )}
      </section>

      <section className="scard">
        <SectionHead
          icon={<FolderOpenOutlined />}
          title="Excel 文件"
          sub={`${exportsList.length} 份记录`}
          actions={
            <>
              {latestExport ? (
                <Button size="small" title={latestExport.fileName} onClick={() => openLocalPath(latestExport.file_path, false)}>
                  打开最新文件
                </Button>
              ) : null}
              {(['annto', 'hengan', 'konka'] as PlatformKey[]).map((p) => (
                <Button
                  key={p}
                  type="link"
                  size="small"
                  style={{ paddingInline: 4 }}
                  onClick={() => openLocalPath(records.exportDirs?.[p] || '', true)}
                >
                  {PLAT[p]}目录
                </Button>
              ))}
            </>
          }
        />
        {pgXls.rows.length ? (
          <>
            <div className="tw" data-scr="xls">
              <table className="t" style={{ minWidth: 900 }}>
                <thead>
                  <tr>
                    <th scope="col" style={{ width: '11%' }}>时间</th>
                    <th scope="col" style={{ width: '9%' }}>平台</th>
                    <th scope="col" style={{ width: '34%' }}>文件</th>
                    <th scope="col" style={{ width: '26%' }}>内容</th>
                    <th scope="col" style={{ width: '20%' }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {pgXls.rows.map((e, idx) => (
                    <tr key={`${e.file_path}-${idx}`}>
                      <td className="w">{mdhm(e.created_at)}</td>
                      <td>{PLAT[e.platform] || e.platform}</td>
                      <td>
                        {e.exists ? (
                          <Button
                            type="link"
                            size="small"
                            style={{ padding: 0, whiteSpace: 'normal', textAlign: 'left', height: 'auto' }}
                            onClick={() => openLocalPath(e.file_path, false)}
                          >
                            <FileExcelOutlined style={{ color: '#1e6f56', marginRight: 6 }} />
                            {e.fileName}
                          </Button>
                        ) : (
                          <>
                            <div>
                              <FileExcelOutlined style={{ color: '#94a3b8', marginRight: 6 }} />
                              {e.fileName}
                            </div>
                            <div className="s">文件不在了</div>
                          </>
                        )}
                      </td>
                      <td>{e.summary || ''}</td>
                      <td>
                        <div className="row" style={{ gap: '4px 8px' }}>
                          <Button
                            type="link"
                            size="small"
                            style={{ padding: 0 }}
                            disabled={!e.exists}
                            onClick={() => openLocalPath(e.file_path, true)}
                          >
                            打开所在目录
                          </Button>
                          {e.txtExists && e.txt_path ? (
                            <>
                              <span className="act-sep" aria-hidden="true">|</span>
                              <Button
                                type="link"
                                size="small"
                                style={{ padding: 0 }}
                                onClick={() => openLocalPath(e.txt_path!, false)}
                              >
                                打开文本
                              </Button>
                            </>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {renderPager(pgXls, setXlsPage)}
          </>
        ) : (
          <p className="blank">还没有 Excel 文件。</p>
        )}
      </section>
    </>
  );
};
