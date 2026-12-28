import React, { useEffect, useState } from 'react';
import { Alert, App as AntdApp, Button, Checkbox, Input, Spin } from 'antd';
import { ClockCircleOutlined, SaveOutlined } from '@ant-design/icons';
import { useAppStore } from '../store/AppContext';
import { NoteBar, PageHead, SectionHead } from '../components/MaintUI';

export const TasksPage: React.FC = () => {
  const { message } = AntdApp.useApp();
  const { overview, overviewErr, config, henganState, saveConfig, saveHenganConfig } = useAppStore();

  const [dpOn, setDpOn] = useState(false);
  const [dpMode, setDpMode] = useState<'interval' | 'daily'>('interval');
  const [dpEvery, setDpEvery] = useState('120');
  const [dpTime, setDpTime] = useState('06:30');
  const [dpRange, setDpRange] = useState('last3d');
  const [dpEmpty, setDpEmpty] = useState(true);
  const [savingAnnto, setSavingAnnto] = useState(false);

  const [hpOn, setHpOn] = useState(false);
  const [hpT1, setHpT1] = useState('14:00');
  const [hpT2, setHpT2] = useState('22:00');
  const [hpEmpty, setHpEmpty] = useState(false);
  const [savingHg, setSavingHg] = useState(false);

  useEffect(() => {
    const d = config?.dailyPush;
    if (!d) return;
    setDpOn(!!d.enabled);
    setDpMode(d.mode === 'daily' ? 'daily' : 'interval');
    setDpEvery(String(d.intervalMinutes || 120));
    setDpTime(d.time || '06:30');
    setDpRange(d.range || 'last3d');
    setDpEmpty(d.notifyWhenEmpty !== false);
  }, [config?.dailyPush]);

  useEffect(() => {
    const hd = henganState?.config?.dailyPush;
    if (!hd) return;
    setHpOn(!!hd.enabled);
    setHpT1(hd.times?.[0] || '14:00');
    setHpT2(hd.times?.[1] || '22:00');
    setHpEmpty(!!hd.notifyWhenEmpty);
  }, [henganState?.config?.dailyPush]);

  const test = !!overview?.testMode;
  const sub = test
    ? '测试模式下不会自动推送。可以分别保存两个平台的设置。'
    : '安得与恒安分别保存，敏思达仅支持手动群发。';

  if (!config || !overview) {
    return (
      <>
        <PageHead title="自动任务" sub={sub} />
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

  const d = config.dailyPush || {};
  const hc = henganState?.config;

  const handleSaveAnnto = async () => {
    const n = Number(dpEvery);
    if (dpMode === 'interval' && !(n >= 5 && n <= 1440)) {
      message.error('间隔要在 5 到 1440 分钟之间。');
      return;
    }
    setSavingAnnto(true);
    await saveConfig({
      dailyPush: {
        enabled: dpOn,
        mode: dpMode,
        intervalMinutes: n,
        time: dpTime,
        range: dpRange,
        statusCodes: [],
        includePending: true,
        notifyWhenEmpty: dpEmpty,
      },
    });
    setSavingAnnto(false);
  };

  const handleSaveHg = async () => {
    setSavingHg(true);
    await saveHenganConfig({
      dailyPush: {
        enabled: hpOn,
        times: [hpT1, hpT2],
        notifyWhenEmpty: hpEmpty,
      },
    });
    setSavingHg(false);
  };

  return (
    <>
      <PageHead title="自动任务" sub={sub} />

      <div className="two-col">
        <section className="scard">
          <SectionHead icon={<ClockCircleOutlined />} title="安得定时推送" sub="按间隔或每天固定时间自动巡检" />
          <div className="sec-body">
            {test && !dpOn ? (
              <Checkbox disabled>定时推送（已锁定）</Checkbox>
            ) : (
              <Checkbox checked={dpOn} onChange={(e) => setDpOn(e.target.checked)}>
                定时推送
              </Checkbox>
            )}

            <div className="fd" role="group" aria-label="获取频率">
              <span>获取频率</span>
              <div className="sg">
                <button
                  type="button"
                  data-a="dpMode"
                  data-v="interval"
                  aria-pressed={dpMode === 'interval'}
                  onClick={() => setDpMode('interval')}
                >
                  每隔一段时间
                </button>
                <button
                  type="button"
                  data-a="dpMode"
                  data-v="daily"
                  aria-pressed={dpMode === 'daily'}
                  onClick={() => setDpMode('daily')}
                >
                  每天固定时间
                </button>
              </div>
            </div>

            <div className="grid">
              {dpMode === 'daily' ? (
                <div className="fd">
                  <label htmlFor="f-dpTime">几点</label>
                  <Input id="f-dpTime" type="time" value={dpTime} onChange={(e) => setDpTime(e.target.value)} />
                </div>
              ) : (
                <div className="fd">
                  <label htmlFor="f-dpEvery">间隔（分钟，5 到 1440）</label>
                  <Input
                    id="f-dpEvery"
                    type="number"
                    min={5}
                    max={1440}
                    value={dpEvery}
                    onChange={(e) => setDpEvery(e.target.value)}
                  />
                </div>
              )}
            </div>

            <div className="fd" role="group" aria-label="获取范围">
              <span>获取范围</span>
              <div className="sg">
                {(
                  [
                    ['last3d', '近 3 天（建议）'],
                    ['last7d', '近 7 天'],
                    ['today', '今天'],
                    ['yesterday', '昨天'],
                  ] as const
                ).map(([v, lbl]) => (
                  <button
                    key={v}
                    type="button"
                    data-a="dpRange"
                    data-v={v}
                    aria-pressed={dpRange === v}
                    onClick={() => setDpRange(v)}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
            </div>

            {/^(today|yesterday)$/.test(dpRange) ? (
              <Alert
                type="warning"
                showIcon
                message="只查一天会漏车：芜湖清水一车货可能装 2～3 天，会被拆散；跨零点确认的车也会漏。建议改成近 3 天，发过的不会重发。"
              />
            ) : null}

            {(d.statusCodes || []).length > 0 || d.includePending === false ? (
              <Alert
                type="warning"
                showIcon
                message="当前只获取部分单据，可能漏单。保存后将获取全部单据，再按规则判断能否发送。"
              />
            ) : null}

            <Checkbox checked={dpEmpty} onChange={(e) => setDpEmpty(e.target.checked)}>
              没有新车时发送空回执
            </Checkbox>

            <div className="save-line">
              <Button type="primary" icon={<SaveOutlined />} loading={savingAnnto} onClick={handleSaveAnnto}>
                保存安得设置
              </Button>
            </div>
          </div>
        </section>

        {hc ? (
          <section className="scard">
            <SectionHead icon={<ClockCircleOutlined />} title="恒安定时推送" sub="固定一天两次，次日不补发" />
            <div className="sec-body">
              {test && !hpOn ? (
                <Checkbox disabled>定时推送（已锁定）</Checkbox>
              ) : (
                <Checkbox checked={hpOn} onChange={(e) => setHpOn(e.target.checked)}>
                  定时推送
                </Checkbox>
              )}

              <div className="grid">
                <div className="fd">
                  <label htmlFor="f-hpT1">第一次</label>
                  <Input
                    id="f-hpT1"
                    type="time"
                    max={hc.dailyPush.latest}
                    value={hpT1}
                    onChange={(e) => setHpT1(e.target.value)}
                  />
                </div>
                <div className="fd">
                  <label htmlFor="f-hpT2">第二次</label>
                  <Input
                    id="f-hpT2"
                    type="time"
                    max={hc.dailyPush.latest}
                    value={hpT2}
                    onChange={(e) => setHpT2(e.target.value)}
                  />
                </div>
              </div>

              <p className="s">
                最晚填 {hc.dailyPush.latest || '23:54'}：程序会随机延后最多 5 分钟，再晚可能跨过零点漏发。第二次之后才发车的，在恒安页提示人工发。
              </p>

              {hc.dailyPush.timesWarning ? (
                <Alert
                  type="warning"
                  showIcon
                  message={`现在保存的时间是 ${hc.dailyPush.times.join('、')}。${hc.dailyPush.timesWarning}`}
                />
              ) : null}

              <Checkbox checked={hpEmpty} onChange={(e) => setHpEmpty(e.target.checked)}>
                没有新车时发送空回执
              </Checkbox>

              <div className="save-line">
                <Button type="primary" icon={<SaveOutlined />} loading={savingHg} onClick={handleSaveHg}>
                  保存恒安设置
                </Button>
              </div>
            </div>
          </section>
        ) : (
          <section className="scard">
            <SectionHead icon={<ClockCircleOutlined />} title="恒安定时推送" sub="待初始化" />
            <div className="sec-body">
              <p className="s">获取过一次恒安后，这里可以设置每天几点推送。</p>
            </div>
          </section>
        )}
      </div>

      <NoteBar text="开启空回执后，全部账号获取成功且没有新车时，群里会收到「无新发货信息」。若账号失效或获取失败，回执会注明数据不完整及对应账号。敏思达只支持手动群发。" />
    </>
  );
};
