import React, { useMemo, useState } from 'react';
import { Alert, Button, Checkbox, Spin } from 'antd';
import { mdhm, whenText } from '../core/format';
import { useAppStore } from '../store/AppContext';
import type { AccountInfo, PlatformKey } from '../types/api';
import { PageHead } from '../components/MaintUI';

const PLAT: Record<PlatformKey, string> = { annto: '安得', hengan: '恒安', konka: '敏思达' };
const TAB_LBL: Record<string, string> = { ready: '可发', review: '需核对', waiting: '暂不可发', sent: '已发送' };

function accName(a: AccountInfo): string {
  return a.platform === 'konka' ? a.name : `${a.platformLabel || PLAT[a.platform]}${a.name}`;
}

export const InitPage: React.FC = () => {
  const {
    overview,
    overviewErr,
    anntoState,
    henganState,
    konkaState,
    accounts,
    busy,
    queryInitPlatforms,
    baselineInit,
    restoreLedger,
    go,
  } = useAppStore();

  const [step, setStep] = useState<0 | 1 | 2>(0);
  const [plats, setPlats] = useState<Record<PlatformKey, boolean>>({ annto: true, hengan: true, konka: true });
  const [confirmStop, setConfirmStop] = useState(false);
  const [confirmMiss, setConfirmMiss] = useState(false);
  const [snapName, setSnapName] = useState('');
  const [doneMsg, setDoneMsg] = useState('');

  const initRows = useMemo(() => {
    if (!overview) return [];
    const list: Array<{
      platform: PlatformKey;
      plate: string;
      place: string;
      time: string;
      isHeld: boolean;
      tag: string;
    }> = [];

    (overview.items || []).forEach((x) => {
      if (!plats[x.platform] || x.isResend) return;
      const include = x.platform === 'annto' ? !!x.time : x.platform === 'hengan' && !!x.canSend;
      if (!include) return;
      list.push({
        platform: x.platform,
        plate: x.plate || '',
        place: x.platform === 'annto' ? `${x.accountName || ''} · ${x.site || ''}` : x.site || '',
        time: x.time || '',
        isHeld: !!x.isHeld,
        tag: TAB_LBL[x.bucket] || '需核对',
      });
    });

    if (plats.konka) {
      (overview.units?.konka || []).forEach((u) => {
        if (u.page === 'records' && u.code === 'ready') {
          list.push({
            platform: 'konka',
            plate: u.plate || '没有车牌',
            place: `${u.account || ''} · ${u.site || ''}`,
            time: u.time || '',
            isHeld: false,
            tag: u.label,
          });
        }
      });
    }
    return list;
  }, [overview, plats]);

  if (!overview) {
    return (
      <>
        <PageHead title="首次接管" sub="换机后，将已发车的旧单记为已发送，防止重新推送。整个过程不会发群。" />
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

  const corrupt = !!overview.ledger?.corrupt;
  const ps: PlatformKey[] = ['annto', 'hengan', 'konka'];
  const miss: string[] = [];

  ps.forEach((p) => {
    if (!plats[p]) return;
    const meta = overview.platformMeta?.[p];
    if (!meta || meta.empty !== false) miss.push(`${PLAT[p]}尚未获取`);
    else if (p === 'annto' && anntoState?.coverageComplete === false) miss.push('安得账号尚未获取完整');
    else if (
      p === 'hengan' &&
      henganState &&
      (henganState.coverageComplete === false ||
        (henganState.coverageComplete == null && (henganState.baseKeys || []).length > 0))
    ) {
      miss.push('恒安基地尚未获取完整');
    } else if (p === 'konka' && konkaState?.complete === false) {
      miss.push('敏思达账号尚未获取完整');
    }
    const pAccs = accounts.filter((a) => a.platform === p);
    const bad = pAccs.filter((a) => a.status === 'expired' || a.status === 'nologin');
    bad.forEach((a) => miss.push(`${accName(a)}未登录`));
    const pm = overview.platformMeta;
    let errs: string[] = [];
    if (p === 'annto') errs = (pm?.annto?.accountErrors || []).map((e) => `安得${e}`);
    if (p === 'hengan') errs = (pm?.hengan?.errors || []).map((e) => `恒安${e}`);
    if (p === 'konka') errs = (pm?.konka?.results || []).filter((r) => !r.ok).map((r) => `${r.name}：${r.message}`);
    errs.filter((e) => !bad.some((a) => e.startsWith(accName(a)))).forEach((e) => miss.push(e));
  });

  const gapAlert = miss.length ? (
    <Alert
      type="warning"
      showIcon
      message={
        <span>
          <b>有车会漏标：</b>
          {miss.join('；')}。请确认登录后获取全部账号，避免漏标或重发。
        </span>
      }
      action={
        <Button size="small" onClick={() => go('accounts')}>
          去登录
        </Button>
      }
    />
  ) : null;

  const steps = ['选择平台与日期', '核对车辆', '完成接管'];
  const selectedPlats = ps.filter((p) => plats[p]);
  const heldCount = initRows.filter((r) => r.isHeld).length;
  const canSubmit = initRows.length > 0 && confirmStop && (!miss.length || confirmMiss) && !busy.init;

  return (
    <>
      <PageHead title="首次接管" sub="换机后，将已发车的旧单记为已发送，防止重新推送。整个过程不会发群。" />

      {corrupt ? (
        <Alert type="warning" showIcon message="发送记录读不出来，恢复之后才能做首次接管。" />
      ) : (
        <section className="scard wizard">
          <ol className="steps-bar">
            {steps.map((lbl, idx) => (
              <li key={lbl} className={step > idx ? 'done' : undefined} aria-current={step === idx ? 'step' : undefined}>
                <span>{step > idx ? '✓' : idx + 1}</span>
                {lbl}
              </li>
            ))}
          </ol>

          <div className="sec-body">
            {step === 0 ? (
              <>
                <div>
                  <h2 style={{ fontSize: 16, fontWeight: 700 }}>本次接管范围</h2>
                  <p className="s" style={{ marginTop: 4 }}>
                    只标记已获取的车辆。请核对各平台日期，确保覆盖同事已发车的时段。
                  </p>
                </div>

                <div className="init-plats">
                  {ps.map((p) => {
                    const on = !!plats[p];
                    return (
                      <label key={p} className={`init-plat${on ? ' on' : ''}`}>
                        <div className="row between">
                          <Checkbox
                            checked={on}
                            onChange={(e) => setPlats((prev) => ({ ...prev, [p]: e.target.checked }))}
                          >
                            <b style={{ fontSize: 15 }}>{PLAT[p]}</b>
                          </Checkbox>
                          <span className="s">{on ? '本次包含' : '跳过'}</span>
                        </div>
                        <div className="s">{whenText(overview.platformMeta?.[p])}</div>
                      </label>
                    );
                  })}
                </div>

                {gapAlert}

                <div className="row wizard-footer">
                  <Button disabled={!!busy.query} loading={!!busy.query} onClick={() => queryInitPlatforms(3, selectedPlats)}>
                    {busy.query ? '获取中…' : '获取近 3 天'}
                  </Button>
                  <Button disabled={!!busy.query} onClick={() => queryInitPlatforms(7, selectedPlats)}>
                    获取近 7 天
                  </Button>
                  <Button
                    type="primary"
                    data-a="initLook"
                    disabled={!selectedPlats.length}
                    onClick={() => {
                      setConfirmStop(false);
                      setConfirmMiss(false);
                      setStep(1);
                    }}
                  >
                    下一步 · 核对车辆
                  </Button>
                </div>
              </>
            ) : step === 1 ? (
              <>
                <div>
                  <b>会把 {initRows.length} 车记为已发送</b>
                  <span className="s" style={{ marginLeft: 8 }}>
                    还没发车和已签收不补发的不动，发车后照常处理。
                  </span>
                </div>

                {heldCount > 0 ? (
                  <Alert
                    type="warning"
                    showIcon
                    message={`其中 ${heldCount} 车安得记录未齐套。标记后剩下的单装车了也不会自动发，需要的话请到「已发送」里重发。`}
                  />
                ) : null}

                {gapAlert}

                {initRows.length ? (
                  <div className="inner scroll" data-scr="initBox">
                    <div className="tw">
                      <table className="t" style={{ minWidth: 560 }}>
                        <thead>
                          <tr>
                            <th scope="col" style={{ width: '12%' }}>平台</th>
                            <th scope="col" style={{ width: '20%' }}>车牌</th>
                            <th scope="col" style={{ width: '32%' }}>账号 / 发货地</th>
                            <th scope="col" style={{ width: '16%' }}>发车</th>
                            <th scope="col" style={{ width: '20%' }}>现在的状态</th>
                          </tr>
                        </thead>
                        <tbody>
                          {initRows.map((v, idx) => (
                            <tr key={`${v.platform}-${v.plate}-${idx}`}>
                              <td>{PLAT[v.platform]}</td>
                              <td className="pl">{v.plate}</td>
                              <td>{v.place}</td>
                              <td className="w">{mdhm(v.time)}</td>
                              <td className={v.isHeld ? 'warn-t' : undefined}>{v.isHeld ? '未齐套' : v.tag}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                ) : (
                  <p className="blank">当前没有需要标记的待发旧车。</p>
                )}

                <Checkbox checked={confirmStop} onChange={(e) => setConfirmStop(e.target.checked)}>
                  同事那台电脑已经停止发送
                </Checkbox>
                {miss.length ? (
                  <Checkbox checked={confirmMiss} onChange={(e) => setConfirmMiss(e.target.checked)}>
                    我知道上面这些账号的旧车没有标记
                  </Checkbox>
                ) : null}

                <div className="row wizard-footer">
                  <Button
                    type="primary"
                    data-a="initGo"
                    disabled={!canSubmit}
                    loading={!!busy.init}
                    onClick={async () => {
                      const n = initRows.length;
                      const res = await baselineInit(selectedPlats);
                      if (res.ok) {
                        setSnapName(res.snap || '');
                        setDoneMsg(`已把 ${n} 辆记为已发，没有发送任何消息。`);
                        setStep(2);
                      }
                    }}
                  >
                    {busy.init ? '标记中…' : '确认记为已发（不发群）'}
                  </Button>
                  <Button data-a="initBack" onClick={() => setStep(0)}>
                    返回上一步
                  </Button>
                </div>
              </>
            ) : (
              <>
                <div className="init-done">{doneMsg}</div>
                <div className="row wizard-footer">
                  {snapName ? (
                    <Button
                      disabled={!!busy.restore}
                      loading={!!busy.restore}
                      onClick={async () => {
                        const ok = await restoreLedger(snapName);
                        if (ok) {
                          setStep(0);
                          setSnapName('');
                        }
                      }}
                    >
                      撤销这次标记
                    </Button>
                  ) : null}
                  <Button type="primary" onClick={() => go('annto')}>
                    查看安得数据
                  </Button>
                </div>
              </>
            )}
          </div>
        </section>
      )}
    </>
  );
};
