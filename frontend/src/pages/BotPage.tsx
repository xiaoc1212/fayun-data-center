import React, { useEffect, useState } from 'react';
import { Button, Input, Spin } from 'antd';
import { CodeOutlined, PlayCircleOutlined, RobotOutlined, SaveOutlined } from '@ant-design/icons';
import { rawWords } from '../core/viewModel';
import { useAppStore } from '../store/AppContext';
import { NoteBar, PageHead, SectionHead } from '../components/MaintUI';

export const BotPage: React.FC = () => {
  const { overview, config, busy, saveConfig, runBotCommand } = useAppStore();

  const [botId, setBotId] = useState('');
  const [secret, setSecret] = useState('');
  const [hook, setHook] = useState('');
  const [allow, setAllow] = useState('');
  const [saving, setSaving] = useState(false);

  const [cmdText, setCmdText] = useState('状态');
  const [cmdOut, setCmdOut] = useState('');

  useEffect(() => {
    const w = config?.wecom;
    if (!w) return;
    setBotId(w.botId || '');
    setAllow((w.allowedUserIds || []).join('、'));
  }, [config?.wecom]);

  if (!config) {
    return (
      <>
        <PageHead title="机器人与口令" sub="管理企业微信连接和口令权限。可在此试运行口令，回复仅在本页显示。" />
        <div style={{ padding: '48px 0', textAlign: 'center' }}>
          <Spin />
        </div>
      </>
    );
  }

  const w = config.wecom || {};
  const svcState = overview?.wecom?.service?.state || '';
  const test = !!overview?.testMode;

  const handleSaveBot = async () => {
    const body: Record<string, unknown> = {
      botId: botId.trim(),
      allowedUserIds: rawWords(allow),
    };
    if (secret.trim()) body.secret = secret.trim();
    if (hook.trim()) body.webhookUrl = hook.trim();
    setSaving(true);
    const ok = await saveConfig({ wecom: body });
    setSaving(false);
    if (ok) {
      setSecret('');
      setHook('');
    }
  };

  const handleRun = async (text?: string) => {
    const t = String(text ?? cmdText).trim();
    if (!t) return;
    if (text !== undefined) setCmdText(text);
    const reply = await runBotCommand(t);
    setCmdOut(reply);
  };

  return (
    <>
      <PageHead title="机器人与口令" sub="管理企业微信连接和口令权限。可在此试运行口令，回复仅在本页显示。" />

      <div className="two-col">
        <section className="scard">
          <SectionHead
            icon={<RobotOutlined />}
            title="企业微信连接"
            actions={
              test ? (
                <span className="s">测试模式，未连接</span>
              ) : svcState === 'connected' ? (
                <span className="status st sent">已连接</span>
              ) : (
                <span className="status st red">未连接</span>
              )
            }
          />
          <div className="sec-body">
            <div className="grid">
              <div className="fd">
                <label htmlFor="f-botId">机器人 BotID</label>
                <Input id="f-botId" autoComplete="off" value={botId} onChange={(e) => setBotId(e.target.value)} />
              </div>
              <div className="fd">
                <label htmlFor="f-secret">机器人 Secret</label>
                <Input.Password
                  id="f-secret"
                  autoComplete="new-password"
                  placeholder={w.hasSecret ? '已填，不改就留空' : '还没填'}
                  value={secret}
                  onChange={(e) => setSecret(e.target.value)}
                />
              </div>
            </div>

            <div className="fd">
              <label htmlFor="f-hook">备用群机器人地址</label>
              <Input.Password
                id="f-hook"
                autoComplete="new-password"
                placeholder={w.hasWebhook ? '已填，不改就留空' : '可以不填'}
                value={hook}
                onChange={(e) => setHook(e.target.value)}
              />
            </div>

            <h3 className="form-group">口令权限</h3>

            <div className="fd">
              <label htmlFor="f-allow">哪些人可以用口令</label>
              <Input
                id="f-allow"
                placeholder="企业微信 userid，用顿号隔开"
                value={allow}
                onChange={(e) => setAllow(e.target.value)}
              />
            </div>

            <div>
              <Button type="primary" icon={<SaveOutlined />} loading={saving} onClick={handleSaveBot}>
                保存机器人配置
              </Button>
            </div>
          </div>
        </section>

        <section className="scard">
          <SectionHead icon={<CodeOutlined />} title="试运行口令" sub="不发送群消息" />
          <div className="sec-body">
            <div className="row">
              <Input
                aria-label="试运行口令"
                style={{ flex: '1 1 200px' }}
                value={cmdText}
                onChange={(e) => setCmdText(e.target.value)}
                onPressEnter={() => handleRun()}
              />
              <Button
                type="primary"
                icon={<PlayCircleOutlined />}
                loading={!!busy.cmd}
                disabled={!!busy.cmd}
                onClick={() => handleRun()}
              >
                {busy.cmd ? '执行中…' : '运行口令'}
              </Button>
            </div>

            <div className="row">
              <span className="s">常用口令：</span>
              {['状态', '分群', '帮助'].map((c) => (
                <Button key={c} size="small" onClick={() => handleRun(c)}>
                  {c}
                </Button>
              ))}
            </div>

            <NoteBar text="导出类口令会查询安得，刷新登录类口令会刷新凭据。状态、分群和帮助只展示信息。" />

            <h3 className="form-group">机器人回复</h3>
            <div className="cmd-out" role="status">
              {cmdOut || '运行口令后，回复将显示在这里。'}
            </div>
          </div>
        </section>
      </div>
    </>
  );
};
