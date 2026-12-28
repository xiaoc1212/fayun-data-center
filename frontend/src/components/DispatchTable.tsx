import React from 'react';
import { Button, Select } from 'antd';
import {
  COLS,
  TAGS,
  brief,
  isUnfolded,
  rowClickAction,
  statusText,
  tagsOf,
  type FoldState,
} from '../core/viewModel';
import type { DispatchUnit, UnitLine } from '../types/api';
import { DocStatusBadge, MiniBadge, VerdictBadge } from './StatusBadges';

export interface DispatchTableColumnConfig {
  hide?: string[];
  rule: Record<string, number>;
  name: Record<string, string | undefined>;
  cap: Record<string, string | undefined>;
  cells: (u: DispatchUnit) => Record<string, React.ReactNode>;
  sub: (line: UnitLine, u: DispatchUnit) => Record<string, React.ReactNode>;
}

interface DispatchTableProps {
  rows: DispatchUnit[];
  total: number;
  page: number;
  pages: number;
  start: number;
  end: number;
  pageSize: number;
  onPageChange: (page: number) => void;
  onPageSizeChange: (size: number) => void;
  colConfig: DispatchTableColumnConfig;
  sel: Record<string, boolean>;
  moved: Record<string, string>;
  drafts: Record<string, unknown>;
  openId: string;
  fold: FoldState;
  onToggleUnit: (id: string, checked: boolean) => void;
  onTogglePage: (ids: string[], checked: boolean) => void;
  onToggleFoldOne: (id: string) => void;
  onOpenRow: (id: string) => void;
}

const TAG_VARIANT: Record<string, '' | 'ok' | 'warn' | 'red' | 'acc'> = {
  [TAGS.old]: 'red',
  [TAGS.edited]: '',
  [TAGS.nomatch]: 'warn',
  [TAGS.manual]: 'warn',
  [TAGS.partial]: 'warn',
  [TAGS.transit]: 'warn',
  [TAGS.plateDiff]: 'warn',
  [TAGS.driverDiff]: 'warn',
  [TAGS.suspect]: 'warn',
};

export const DispatchTable: React.FC<DispatchTableProps> = ({
  rows,
  total,
  page,
  pages,
  start,
  end,
  pageSize,
  onPageChange,
  onPageSizeChange,
  colConfig,
  sel,
  moved,
  drafts,
  openId,
  fold,
  onToggleUnit,
  onTogglePage,
  onToggleFoldOne,
  onOpenRow,
}) => {
  const hiddenSet = new Set(colConfig.hide || []);
  const cols = COLS.filter((c) => !hiddenSet.has(c.key));
  const bodyCols = cols.slice(1);

  const exportableRows = rows.filter((u) => u.canExport);
  const allPageChecked = exportableRows.length > 0 && exportableRows.every((u) => !!sel[u.id]);

  const handleRowClick = (e: React.MouseEvent<HTMLTableRowElement>, id: string) => {
    const target = e.target as HTMLElement;
    const action = rowClickAction({
      pickCell: !!target.closest('.pickcell'),
      control: !!target.closest('button,a,input,select,textarea,label,summary'),
      selection: String(window.getSelection() || ''),
    });
    if (action === 'open') onOpenRow(id);
  };

  return (
    <>
      <table className="t bt">
        <thead>
          <tr>
            {cols.map((c) => {
              const cls = `${c.key === 'pick' ? 'pickcell ' : ''}c-${c.key}${c.num ? ' n' : ''}${c.own ? ' own' : ''}`;
              const cap = colConfig.cap[c.key] !== undefined ? colConfig.cap[c.key] : c.cap;
              const ruleNo = colConfig.rule[c.key];
              const titleText = colConfig.name[c.key] || c.name;
              const style = c.width ? ({ '--w': `${c.width}px` } as React.CSSProperties) : undefined;

              return (
                <th key={c.key} scope="col"
                  title={[titleText, cap, ruleNo && '对应规则 ' + ruleNo].filter(Boolean).join(' · ')}
                  className={cls} style={style}>
                  {c.key === 'pick' ? (
                    <label>
                      <input
                        type="checkbox"
                        data-c="unitPage"
                        aria-label="全选本页"
                        title="仅勾选或取消本页可选项"
                        ref={(el) => {
                          if (el) el.indeterminate = !allPageChecked && exportableRows.some((u) => sel[u.id]);
                        }}
                        checked={allPageChecked}
                        disabled={!exportableRows.length}
                        onChange={(ev) =>
                          onTogglePage(
                            exportableRows.map((u) => u.id),
                            ev.target.checked,
                          )
                        }
                      />
                    </label>
                  ) : (
                    <>
                      {titleText}
                      {cap ? <small>{cap}</small> : null}
                    </>
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((u) => {
            const custom = colConfig.cells(u);
            const lineCount = u.lines.length;
            const expanded = lineCount > 1 && isUnfolded(u, fold);
            const groupName = u.group?.name || '';
            const countText = `${u.code === 'unverified' ? '?' : u.readyCount}/${u.totalCount}`;
            const countEl =
              lineCount > 1 ? (
                <button
                  type="button"
                  className="fold-btn"
                  aria-expanded={expanded}
                  aria-label={`${expanded ? '收起' : '展开'} ${lineCount} 张明细`}
                  onClick={() => onToggleFoldOne(u.id)}
                >
                  <b>{countText}</b>
                  {expanded ? ' ▴' : ' ▾'}
                </button>
              ) : (
                <b>{countText}</b>
              );

            const unitTags = tagsOf(u, !!drafts[u.id]).filter((t) => t !== TAGS.nomatch);
            const why = brief(u);
            const pickLabel = [u.driver, u.plate].filter(Boolean).join(' ') || u.orderNos[0] || '这一行';

            const cellMap: Record<string, React.ReactNode> = {
              ...custom,
              code: (
                <>
                  <div>
                    <VerdictBadge code={u.code} label={u.label} />
                    <span className="only-s">{countEl}</span>
                  </div>
                  {unitTags.length || moved[u.id] ? (
                    <div className="s">
                      <div className="marks">
                        {unitTags.map((t) => (
                          <MiniBadge key={t} text={t} variant={TAG_VARIANT[t] || ''} />
                        ))}
                        {moved[u.id] ? <MiniBadge text="已确认" variant="red" /> : null}
                      </div>
                    </div>
                  ) : why ? (
                    <div className="s">
                      <span title={u.reason || why}>{why}</span>
                    </div>
                  ) : null}
                </>
              ),
              status: u.statuses.map((z, idx) => (
                <div key={`${z}-${idx}`}>
                  <DocStatusBadge text={statusText(z)} />
                </div>
              )),
              whole: countEl,
              from:
                custom.from !== undefined ? (
                  custom.from
                ) : (
                  <>
                    <div>
                      <span className="el" title={u.site || '未知'}>
                        {u.site || '未知'}
                      </span>
                    </div>
                    <div className="s">
                      <span className="el only-m" title={[u.account, groupName].filter(Boolean).join(' · ')}>
                        {[u.account, groupName].filter(Boolean).join(' · ')}
                      </span>
                    </div>
                  </>
                ),
              account: custom.account !== undefined ? custom.account : u.account || u.site || '-',
              group: (
                <span className="el" title={groupName || '-'}>
                  {groupName || '-'}
                </span>
              ),
              no: (
                <>
                  {u.orderNos.slice(0, u.orderNos.length > 2 ? 1 : 2).map((z) => (
                    <div key={z} className="nw">
                      {z}
                    </div>
                  ))}
                  {u.orderNos.length > 2 ? <div className="s">另 {u.orderNos.length - 1} 张</div> : null}
                </>
              ),
            };

            const rowClasses = [
              openId === u.id ? 'open' : '',
              sel[u.id] ? 'on' : '',
              u.kind === 'pending' ? 'dim' : '',
              u.hasSent ? 'old' : '',
              u.partial ? 'part' : '',
            ]
              .filter(Boolean)
              .join(' ');

            return (
              <React.Fragment key={u.id}>
                <tr data-row={u.id} className={rowClasses} onClick={(e) => handleRowClick(e, u.id)}>
                  <td className="pickcell c-pick">
                    <label>
                      <input
                        type="checkbox"
                        data-c="unit"
                        data-v={u.id}
                        aria-label={`选择 ${pickLabel}`}
                        checked={!!sel[u.id]}
                        disabled={!u.canExport}
                        onChange={(ev) => onToggleUnit(u.id, ev.target.checked)}
                      />
                    </label>
                  </td>
                  {bodyCols.map((c) => (
                    <td key={c.key} className={`c-${c.key}${c.num ? ' n' : ''}`}>
                      {cellMap[c.key] ?? null}
                    </td>
                  ))}
                </tr>

                {expanded
                  ? u.lines.map((line, lIdx) => {
                      const subCells = colConfig.sub(line, u);
                      const mergedSub: Record<string, React.ReactNode> = {
                        ...subCells,
                        status: <DocStatusBadge text={statusText(line.status)} />,
                        no: <span className="nw">{line.cp}</span>,
                      };
                      return (
                        <tr
                          key={`${u.id}-sub-${line.cp}-${lIdx}`}
                          data-row={u.id}
                          className={`sub-row${openId === u.id ? ' open' : ''}`}
                          onClick={(e) => handleRowClick(e, u.id)}
                        >
                          <td className="pickcell c-pick" />
                          {bodyCols.map((c) => (
                            <td key={c.key} className={`c-${c.key}${c.num ? ' n' : ''}`}>
                              {mergedSub[c.key] ?? null}
                            </td>
                          ))}
                        </tr>
                      );
                    })
                  : null}
              </React.Fragment>
            );
          })}
        </tbody>
      </table>

      {total > 0 ? (
        <div className="pager">
          <div className="row">
            <span className="s">
              当前显示第 <b>{start}–{end}</b> 条，共 <b>{total}</b> 条
            </span>
            <Select
              size="small"
              aria-label="每页显示条数"
              value={pageSize}
              style={{ width: 106 }}
              onChange={(val) => onPageSizeChange(val)}
              options={[
                { value: 20, label: '20 条/页' },
                { value: 50, label: '50 条/页' },
                { value: 100, label: '100 条/页' },
                { value: 0, label: '全部显示' },
              ]}
            />
          </div>
          {pages > 1 ? (
            <div className="row">
              <Button size="small" disabled={page <= 1} onClick={() => onPageChange(1)}>
                首页
              </Button>
              <Button size="small" disabled={page <= 1} onClick={() => onPageChange(page - 1)}>
                上一页
              </Button>
              <span style={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums', padding: '0 4px' }}>
                第 {page} / {pages} 页
              </span>
              <Button size="small" disabled={page >= pages} onClick={() => onPageChange(page + 1)}>
                下一页
              </Button>
              <Button size="small" disabled={page >= pages} onClick={() => onPageChange(pages)}>
                末页
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}
    </>
  );
};
