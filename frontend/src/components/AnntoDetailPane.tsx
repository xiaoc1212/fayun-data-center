import React, { useEffect, useState } from 'react';
import { Button, Input } from 'antd';
import { CloseOutlined, CopyOutlined, EditOutlined, UndoOutlined } from '@ant-design/icons';
import { estimateLines, fmtNum, md, mdhm } from '../core/format';
import { useAppStore } from '../store/AppContext';
import type { DispatchUnit } from '../types/api';
import { DocStatusBadge, VerdictBadge } from './StatusBadges';

interface AnntoDetailPaneProps {
  unit: DispatchUnit;
  onClose: () => void;
  onConfirmUnit: (u: DispatchUnit) => void;
  onUnconfirmUnit: (id: string) => void;
}

export const AnntoDetailPane: React.FC<AnntoDetailPaneProps> = ({
  unit,
  onClose,
  onConfirmUnit,
  onUnconfirmUnit,
}) => {
  const {
    moved,
    drafts,
    setDrafts,
    lostDrafts,
    setLostDrafts,
    busy,
    saveDriverPlate,
    resolveUncertain,
    copyText,
    jumpNewAlias,
  } = useAppStore();

  const [editingPlate, setEditingPlate] = useState(false);
  const [plateInput, setPlateInput] = useState('');

  useEffect(() => {
    setEditingPlate(false);
    setPlateInput('');
  }, [unit.id]);

  const isConfirmed = !!moved[unit.id];
  const draft = drafts[unit.id];
  const lost = lostDrafts[unit.id];
  const lockMsg = !unit.canSend;
  const msgValue = draft ? draft.text : unit.message || '';

  const paneTitle = unit.kind === 'truck' ? unit.driver || '没有司机' : unit.plate || '没有车牌';
  const paneSub =
    unit.kind === 'truck'
      ? unit.keys.length
        ? `${unit.lines.filter((x) => x.counted).length} 张 CP 合成 1 条消息${
            unit.since && md(unit.since) !== md(unit.time) ? `，${md(unit.since)} 到 ${md(unit.time)} 装车` : ''
          }`
        : '还没发车'
      : [unit.driver, unit.site || '未知中心', unit.account].filter(Boolean).join(' · ');

  const renderActionBox = () => {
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
    if (unit.code === 'repost') {
      return (
        <div className="act">
          <span>发过之后在途车牌变了，这次会补发一次。</span>
        </div>
      );
    }
    if (!unit.canSend && unit.reason) {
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

  const handleSavePlate = async () => {
    if (!unit.site || !unit.driver) return;
    const ok = await saveDriverPlate(unit.site, unit.driver, plateInput.trim());
    if (ok) setEditingPlate(false);
  };

  return (
    <aside className="pane" aria-label="车辆详情">
      <div className="ph">
        <span className="pt">{paneTitle}</span>
        <VerdictBadge code={unit.code} label={unit.label} />
        <span className="grow" />
        <Button size="small" icon={<CloseOutlined />} aria-label="关闭详情" onClick={onClose}>
          关闭
        </Button>
      </div>
      <div className="s">{paneSub}</div>

      {renderActionBox()}

      {unit.kind === 'truck' && unit.keys.length > 0 ? (
        <div className="plate-box">
          <div className="row">
            <span>
              真实车牌 <b className="pl">{unit.plate || '未定'}</b>
            </span>
            <span className="s">来自{unit.plateSource || '-'}</span>
            <span className="grow" />
            {!editingPlate ? (
              <Button
                size="small"
                icon={<EditOutlined />}
                onClick={() => {
                  setPlateInput(unit.fixedPlate || unit.plate || '');
                  setEditingPlate(true);
                }}
              >
                修改固定车牌
              </Button>
            ) : null}
          </div>
          {editingPlate ? (
            <>
              <div className="row">
                <Input
                  size="small"
                  aria-label="新的固定车牌"
                  placeholder="完整车牌，例如 皖N12345"
                  value={plateInput}
                  style={{ flex: '1 1 130px' }}
                  onChange={(e) => setPlateInput(e.target.value)}
                  onPressEnter={handleSavePlate}
                />
                <Button size="small" type="primary" loading={!!busy.plate} onClick={handleSavePlate}>
                  保存
                </Button>
                <Button size="small" onClick={() => setEditingPlate(false)}>
                  取消
                </Button>
              </div>
              <p className="s">司机换车时用。保存后立即生效，以后也按它发。有拍照识别的车仍优先用识别结果。</p>
            </>
          ) : unit.fixedPlate && unit.fixedPlate !== unit.plate ? (
            <p className="s">固定车牌是 {unit.fixedPlate}，这一车有拍照识别，优先用识别结果。</p>
          ) : null}
        </div>
      ) : null}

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
      ) : (
        <p className="s">还没发车，发车后才有群消息。</p>
      )}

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

      <div className="h3">单据 {unit.lines.length} 张</div>
      <ul className="lines">
        {unit.lines.map((d, idx) => (
          <li key={`${d.cp}-${idx}`}>
            <span className="nw" style={{ fontWeight: 600 }}>
              {d.cp}
            </span>
            <DocStatusBadge text={d.status} />
            <span className="s">
              {[
                d.time ? mdhm(d.time) : '未发车',
                d.plate ? `在途 ${d.plate}` : '',
                `${fmtNum(d.volume, 4)} 方${d.counted ? '' : '，未计入'}`,
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </li>
        ))}
      </ul>

      <div className="h3">收货地址</div>
      <p className="s brk" style={{ color: '#334155' }}>
        {unit.address || '没有'}
      </p>
      <p className="s">{[unit.driver, unit.phone, unit.site, unit.account].filter(Boolean).join(' · ')}</p>
    </aside>
  );
};
