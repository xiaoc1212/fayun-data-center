import React from 'react';
import { Button, Input } from 'antd';
import { CloseOutlined, CopyOutlined, UndoOutlined } from '@ant-design/icons';
import { estimateLines } from '../core/format';
import { useAppStore } from '../store/AppContext';
import type { DispatchUnit } from '../types/api';
import { VerdictBadge } from './StatusBadges';

interface DetailPaneProps {
  unit: DispatchUnit;
  title: string;
  subtitle: string;
  onClose: () => void;
  onConfirmUnit: (u: DispatchUnit) => void;
  onUnconfirmUnit: (id: string) => void;
  customAction?: React.ReactNode;
  topSlot?: React.ReactNode;
  moreSlot?: React.ReactNode;
}

export const DetailPane: React.FC<DetailPaneProps> = ({
  unit,
  title,
  subtitle,
  onClose,
  onConfirmUnit,
  onUnconfirmUnit,
  customAction,
  topSlot,
  moreSlot,
}) => {
  const { moved, drafts, setDrafts, lostDrafts, setLostDrafts, resolveUncertain, copyText, jumpNewAlias } =
    useAppStore();

  const isConfirmed = !!moved[unit.id];
  const draft = drafts[unit.id];
  const lost = lostDrafts[unit.id];
  const lockMsg = !unit.canSend;
  const msgValue = draft ? draft.text : unit.message || '';

  const renderDefaultAction = () => {
    if (customAction !== undefined) return customAction;
    if (isConfirmed) {
      return (
        <div className="act red">
          <span>已人工确认，会进入群发预览，发送前还会再核对一次。</span>
          <div className="row">
            <Button size="small" onClick={() => onUnconfirmUnit(unit.id)}>
              撤销确认
            </Button>
          </div>
        </div>
      );
    }
    if (unit.code === 'uncertain') {
      return (
        <div className="act">
          <span>上次发送时企业微信没有回应。请先到群里看有没有收到。</span>
          <div className="row">
            <Button size="small" onClick={() => resolveUncertain(unit, 'mark_sent')}>
              群里有，记为已发
            </Button>
            <Button size="small" onClick={() => resolveUncertain(unit, 'allow_retry')}>
              群里没有，允许重发
            </Button>
          </div>
        </div>
      );
    }
    if (unit.code === 'held') {
      return (
        <div className="act">
          <span>当前未齐套：{(unit.pendingList || []).join('、') || unit.reason}。</span>
          <div className="row">
            <Button size="small" danger onClick={() => onConfirmUnit(unit)}>
              我已核对，提前发这一车
            </Button>
          </div>
        </div>
      );
    }
    if (unit.code === 'unverified') {
      return (
        <div className="act">
          <span>没查到结果，齐套未核实，自动推送先不发，等下一轮再查。</span>
          <div className="row">
            <Button size="small" danger onClick={() => onConfirmUnit(unit)}>
              我已核实齐套，允许发送
            </Button>
          </div>
        </div>
      );
    }
    if (unit.code === 'mixed') {
      return (
        <div className="act red">
          <span>混有发过的旧单，自动推送已拦下。是同一车货就整车再发；如果是下一趟，先在下面把旧单内容删掉再发。</span>
          <div className="row">
            <Button size="small" danger onClick={() => onConfirmUnit(unit)}>
              我已核对，允许发送
            </Button>
          </div>
        </div>
      );
    }
    if (unit.code === 'sent') {
      return (
        <div className="act">
          <span>
            {(unit.reason || '')} 已发到{unit.group?.name || '目标群'}。
          </span>
          {unit.canSend ? (
            <div className="row">
              <Button size="small" danger onClick={() => onConfirmUnit(unit)}>
                要重发这一车
              </Button>
            </div>
          ) : null}
        </div>
      );
    }
    if (unit.manual) {
      return (
        <div className="act">
          <span>{unit.manual}。</span>
        </div>
      );
    }
    if (unit.code === 'repost') {
      return (
        <div className="act">
          <span>发过之后在途车牌变了，这次会补发一次。</span>
        </div>
      );
    }
    if ((unit.refetch || !unit.canSend) && unit.reason) {
      return (
        <div className="act">
          <span>{unit.reason}。</span>
        </div>
      );
    }
    return null;
  };

  const handleMessageChange = (val: string) => {
    const base = unit.message || '';
    setDrafts((prev) => {
      const next = { ...prev };
      if (val === base) delete next[unit.id];
      else next[unit.id] = { base, text: val };
      return next;
    });
  };

  return (
    <aside className="pane" aria-label="车辆详情">
      <div className="ph">
        <span className="pt">{title}</span>
        <VerdictBadge code={unit.code} label={unit.label} />
        <span className="grow" />
        <Button size="small" icon={<CloseOutlined />} aria-label="关闭详情" onClick={onClose}>
          关闭
        </Button>
      </div>
      <div className="s">{subtitle}</div>

      {renderDefaultAction()}
      {topSlot}

      {unit.message ? (
        <>
          <div className="h3">
            <span>群消息</span>
            <small>
              {lockMsg
                ? '现在不能发，这是按当前数据预排的'
                : draft
                  ? '已手改，会原样带进群发预览'
                  : '可以直接改字'}
            </small>
          </div>
          <Input.TextArea
            id="umsg"
            value={msgValue}
            readOnly={lockMsg}
            autoSize={{ minRows: Math.min(6, estimateLines(msgValue)), maxRows: 18 }}
            style={{ background: lockMsg ? '#f8fafc' : '#ffffff', fontSize: 13, lineHeight: 1.6 }}
            onChange={(e) => handleMessageChange(e.target.value)}
          />
          <div className="row">
            <Button size="small" icon={<CopyOutlined />} onClick={() => copyText(msgValue)}>
              复制
            </Button>
            {draft ? (
              <Button
                size="small"
                icon={<UndoOutlined />}
                onClick={() =>
                  setDrafts((prev) => {
                    const next = { ...prev };
                    delete next[unit.id];
                    return next;
                  })
                }
              >
                恢复原文
              </Button>
            ) : null}
            <span className="grow" />
            <span className={`s${unit.group?.bound ? '' : ' warn-t'}`}>
              发到：{unit.group?.name || '未分群'}
              {unit.group?.bound ? '' : '（未绑定）'}
            </span>
          </div>

          {lost != null ? (
            <div className="act">
              <span>数据更新后原文变了，之前手改的内容没有套用。</span>
              <details open>
                <summary>看之前改的内容</summary>
                <div className="old-draft">{lost}</div>
              </details>
              <div className="row">
                <Button
                  size="small"
                  onClick={() => {
                    setDrafts((prev) => ({ ...prev, [unit.id]: { base: unit.message || '', text: lost } }));
                    setLostDrafts((prev) => {
                      const next = { ...prev };
                      delete next[unit.id];
                      return next;
                    });
                  }}
                >
                  核对过，继续用它
                </Button>
                <Button
                  size="small"
                  onClick={() =>
                    setLostDrafts((prev) => {
                      const next = { ...prev };
                      delete next[unit.id];
                      return next;
                    })
                  }
                >
                  不用了
                </Button>
              </div>
            </div>
          ) : null}
        </>
      ) : unit.kind !== 'plan' ? (
        <p className="s">还没发车，发车后才有群消息。</p>
      ) : null}

      <div className="h3">逐条判定</div>
      <ul className="checks">
        {unit.checks.map((c, idx) => (
          <li key={`${c.title}-${idx}`} className={c.state}>
            <i aria-hidden="true">{c.state === 'ok' ? '✓' : c.state === 'no' ? '✕' : '!'}</i>
            <b>{c.title}</b>
            <span>{c.detail}</span>
          </li>
        ))}
      </ul>
      {unit.fallbackName ? (
        <Button
          type="link"
          size="small"
          style={{ padding: 0, alignSelf: 'flex-start' }}
          onClick={() => {
            const d = unit.destination || '';
            jumpNewAlias(/客户$/.test(d) ? d.replace(/客户$/, '') : '');
          }}
        >
          维护仓库简称
        </Button>
      ) : null}

      {moreSlot}
    </aside>
  );
};
