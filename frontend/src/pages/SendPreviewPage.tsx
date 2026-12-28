import React from 'react';
import { Alert, Button, Checkbox, Empty, Input, Segmented, Select } from 'antd';
import { ArrowLeftOutlined, FolderOpenOutlined, SendOutlined } from '@ant-design/icons';
import { estimateLines, mdhm } from '../core/format';
import { useAppStore } from '../store/AppContext';
import type { PreviewCard } from '../types/api';

const PLAT_NAMES: Record<string, string> = { annto: '安得', hengan: '恒安', konka: '敏思达' };

function cardFlag(c: PreviewCard): string {
  return [
    c.isResend ? `重发${c.sentAt ? `，${mdhm(c.sentAt)} 发过` : ''}` : '',
    c.isHeld
      ? c.early
        ? c.isUnverified
          ? '齐套未核实，人工确认发送'
          : '未齐套，人工提前发'
        : '含未确认的未齐套单，请返回逐车核对'
      : '',
    c.isUncertain ? '上次结果不明' : '',
    c.extra ? `带上了没勾选的 ${c.extra} 张单` : '',
  ]
    .filter(Boolean)
    .join('；');
}

export const SendPreviewPage: React.FC = () => {
  const {
    confirm,
    setConfirm,
    clearSelection,
    overview,
    drafts,
    setDrafts,
    executeSend,
    resolveAttempt,
    openLocalPath,
    refresh,
    go,
  } = useAppStore();

  if (!confirm) {
    return (
      <div className="band" style={{ padding: 36 }}>
        <Empty description="当前没有待核对的消息">
          <Button type="primary" onClick={() => go('annto')}>
            返回安得列表
          </Button>
        </Empty>
      </div>
    );
  }

  const allCards = confirm.groups.flatMap((g) => g.cards);
  const totalCount = allCards.length;
  const flaggedCount = allCards.filter((c) => c.early || (!confirm.personal && cardFlag(c))).length;
  const unkCount = allCards.filter((c) => c.out === 'unknown').length;
  const failCount = allCards.filter((c) => c.out === 'fail').length;
  const corrupt = !!overview?.ledger?.corrupt;
  const personalTargets = overview?.wecom?.personalTargets || [];

  const cantSend =
    confirm.test ||
    confirm.busy ||
    !totalCount ||
    corrupt ||
    allCards.some((c) => c.isUncertain || (c.isHeld && !c.early) || !c.text.trim()) ||
    (!confirm.ack && flaggedCount > 0) ||
    (confirm.personal && !confirm.personalTarget.trim());

  const title = !confirm.done
    ? `核对 ${totalCount} 条消息，${confirm.personal ? '发给个人' : `发到 ${confirm.groups.length} 个群`}`
    : confirm.personal
      ? failCount
        ? '部分未发给个人'
        : '已发给个人'
      : [unkCount ? `${unkCount} 条结果不明` : '', failCount ? `${failCount} 条发送失败` : '']
          .filter(Boolean)
          .join('，') || '全部发送成功';

  const updateCardText = (gi: number, ci: number, text: string) => {
    const card = confirm.groups[gi]?.cards[ci];
    if (!card) return;
    setConfirm((prev) => {
      if (!prev) return prev;
      const groups = prev.groups.map((g, gIdx) =>
        gIdx !== gi
          ? g
          : { ...g, cards: g.cards.map((c, cIdx) => (cIdx !== ci ? c : { ...c, text })) },
      );
      return { ...prev, groups };
    });
    if (card.unitId) {
      setDrafts((prev) => {
        const next = { ...prev };
        if (text === (card.base || '')) delete next[card.unitId!];
        else next[card.unitId!] = { base: card.base || '', text };
        return next;
      });
    }
  };

  const dropCard = (gi: number, ci: number) => {
    const card = confirm.groups[gi].cards[ci];
    clearSelection(card.unitIds ?? (card.unitId ? [card.unitId] : []));
    setConfirm((prev) => {
      if (!prev) return prev;
      const groups = prev.groups
        .map((g, gIdx) =>
          gIdx !== gi ? g : { ...g, cards: g.cards.filter((_, cIdx) => cIdx !== ci) },
        )
        .filter((g) => g.cards.length > 0);
      return { ...prev, groups, ack: false };
    });
  };

  return (
    <div className="bd">
      <header className="head">
        <div className="row">
          <Button
            size="small"
            icon={<ArrowLeftOutlined />}
            disabled={confirm.busy}
            onClick={() => go(confirm.source)}
          >
            返回列表
          </Button>
          <h1>{title}</h1>
        </div>

        {!confirm.done && totalCount > 0 ? (
          <div className="row" style={{ gap: '8px 14px' }}>
            <div className="row" style={{ gap: 6 }}>
              <span className="s" style={{ fontWeight: 600 }}>
                发送方式：
              </span>
              <Segmented
                size="small"
                value={confirm.personal ? 'me' : 'group'}
                options={[
                  { label: '发到群', value: 'group' },
                  { label: '发给个人', value: 'me' },
                ]}
                onChange={(v) =>
                  setConfirm((prev) => (prev ? { ...prev, personal: v === 'me' } : prev))
                }
              />
            </div>

            {confirm.personal ? (
              personalTargets.length > 1 ? (
                <Select
                  size="small"
                  style={{ width: 170 }}
                  value={confirm.personalTarget}
                  options={personalTargets.map((t) => ({ value: t.id, label: t.label || t.id }))}
                  onChange={(val) =>
                    setConfirm((prev) => (prev ? { ...prev, personalTarget: val } : prev))
                  }
                />
              ) : personalTargets.length === 0 ? (
                <Input
                  size="small"
                  style={{ width: 190 }}
                  placeholder="你的企业微信 userid"
                  value={confirm.personalTarget}
                  onChange={(e) =>
                    setConfirm((prev) => (prev ? { ...prev, personalTarget: e.target.value } : prev))
                  }
                />
              ) : null
            ) : null}

            {flaggedCount > 0 ? (
              <Checkbox
                checked={confirm.ack}
                style={{ color: '#b91c1c', fontWeight: 600 }}
                onChange={(e) =>
                  setConfirm((prev) => (prev ? { ...prev, ack: e.target.checked } : prev))
                }
              >
                已核对，确认发送标红的 {flaggedCount} 条
              </Checkbox>
            ) : null}

            <Button
              type="primary"
              icon={<SendOutlined />}
              disabled={cantSend}
              loading={confirm.busy}
              onClick={executeSend}
            >
              {confirm.busy
                ? '发送中…'
                : `${confirm.personal ? '发给个人 ' : '确认发送 '}${totalCount} 条`}
            </Button>
          </div>
        ) : confirm.done && confirm.files?.length ? (
          <div className="row">
            {confirm.files.map((e) => (
              <Button key={e.file_path} type="primary" onClick={() => openLocalPath(e.file_path, false)}>
                打开{PLAT_NAMES[e.platform] || e.platform} Excel
              </Button>
            ))}
            <Button icon={<FolderOpenOutlined />} onClick={() => openLocalPath(confirm.files![0].file_path, true)}>
              打开所在目录
            </Button>
          </div>
        ) : null}
      </header>

      {confirm.note ? (
        <Alert type={unkCount || failCount ? 'warning' : 'info'} showIcon message={confirm.note} />
      ) : confirm.busy ? (
        <Alert type="info" showIcon message="一条一条发，每条隔几秒。发完会在这里显示每辆车的结果，请先不要关掉页面。" />
      ) : confirm.personal ? (
        <Alert type="info" showIcon message="发给个人不算已发送，也不写 Excel；安得、恒安和敏思达均支持带上手改后的文字。" />
      ) : confirm.test ? (
        <Alert type="info" showIcon message="测试模式 · 仅可预览，实际发送已锁定。" />
      ) : null}

      {!totalCount ? (
        <div className="band" style={{ padding: 40 }}>
          <Empty description="没有要发的车了，返回列表重新选。">
            <Button type="primary" onClick={() => go(confirm.source)}>
              返回列表
            </Button>
          </Empty>
        </div>
      ) : (
        <div className="gps">
          {confirm.groups.map((g, gi) => (
            <section
              key={`${g.groupName}-${gi}`}
              className="gps-card"
              style={{ flex: `${g.cards.length} 1 ${g.cards.length > 2 ? 900 : g.cards.length * 300}px` }}
            >
              <h2>
                {g.groupName}
                <span className="s">{g.cards.length} 条</span>
              </h2>
              {!g.chatId && !confirm.personal && !confirm.done ? (
                <p className="warn-t" style={{ marginBottom: 10 }}>
                  {g.routeWarn || '这个群还没绑定'}
                </p>
              ) : null}
              <div className="cards">
                {g.cards.map((c, ci) => {
                  const fl = cardFlag(c);
                  const isRed = !confirm.done && (!confirm.personal || c.early) && !!fl;
                  const statusLabel = confirm.done
                    ? c.out === 'sent'
                      ? confirm.personal
                        ? '已发给个人'
                        : '已发送'
                      : c.out === 'unknown'
                        ? '结果不明'
                        : c.out === 'back'
                          ? '已放回可发'
                          : '发送失败'
                    : fl
                      ? fl
                      : c.unitId && drafts[c.unitId]
                        ? '已手改'
                        : c.site;

                  return (
                    <div
                      key={`${c.primaryKey}-${ci}`}
                      className={`msg-card${isRed ? ' red' : c.out === 'unknown' ? ' unk' : ''}`}
                    >
                      <div className="row between">
                        <span className="pl" style={{ fontSize: 16 }}>
                          {c.plate}
                        </span>
                        <span
                          className={
                            isRed || c.out === 'fail'
                              ? 'bad-t b7'
                              : c.out === 'sent'
                                ? 'ok-t b7'
                                : c.out === 'unknown'
                                  ? 'warn-t b7'
                                  : 's'
                          }
                          style={{ fontSize: 12 }}
                        >
                          {statusLabel}
                        </span>
                      </div>
                      {!confirm.done ? (
                        <>
                          {c.isHeld && c.heldReason ? <span className="s bad-t">{c.heldReason}</span> : null}
                          {c.merged ? <span className="s">{c.keys.length} 张单合并成这一条</span> : null}
                          <Input.TextArea
                            aria-label={`${c.plate} 的消息`}
                            value={c.text}
                            readOnly={confirm.busy}
                            autoSize={{ minRows: Math.min(6, estimateLines(c.text)), maxRows: 18 }}
                            style={{ background: '#ffffff', fontSize: 13, lineHeight: 1.55 }}
                            onChange={(e) => updateCardText(gi, ci, e.target.value)}
                          />
                          <Button
                            type="link"
                            size="small"
                            style={{ padding: 0, alignSelf: 'flex-start' }}
                            disabled={confirm.busy}
                            onClick={() => dropCard(gi, ci)}
                          >
                            这辆先不发
                          </Button>
                        </>
                      ) : c.out === 'unknown' ? (
                        <>
                          <span className="warn-t">企业微信没有回应，不知道群里有没有收到。请到群里看一眼再选。</span>
                          <div className="row">
                            <Button
                              size="small"
                              onClick={async () => {
                                const ok = await resolveAttempt(c.platform, c.primaryKey, 'mark_sent', c.attempt);
                                if (ok) {
                                  setConfirm((prev) =>
                                    prev
                                      ? {
                                          ...prev,
                                          groups: prev.groups.map((grp, gIdx) =>
                                            gIdx !== gi
                                              ? grp
                                              : {
                                                  ...grp,
                                                  cards: grp.cards.map((crd, cIdx) =>
                                                    cIdx !== ci ? crd : { ...crd, out: 'sent' },
                                                  ),
                                                },
                                          ),
                                        }
                                      : prev,
                                  );
                                  refresh();
                                }
                              }}
                            >
                              群里有，记为已发
                            </Button>
                            <Button
                              size="small"
                              onClick={async () => {
                                const ok = await resolveAttempt(c.platform, c.primaryKey, 'allow_retry', c.attempt);
                                if (ok) {
                                  setConfirm((prev) =>
                                    prev
                                      ? {
                                          ...prev,
                                          groups: prev.groups.map((grp, gIdx) =>
                                            gIdx !== gi
                                              ? grp
                                              : {
                                                  ...grp,
                                                  cards: grp.cards.map((crd, cIdx) =>
                                                    cIdx !== ci ? crd : { ...crd, out: 'back' },
                                                  ),
                                                },
                                          ),
                                        }
                                      : prev,
                                  );
                                  refresh();
                                }
                              }}
                            >
                              群里没有，放回可发
                            </Button>
                          </div>
                        </>
                      ) : c.err ? (
                        <span className="s brk">{c.err}</span>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      )}
    </div>
  );
};
