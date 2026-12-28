import React from 'react';
import { Button, Card, Result } from 'antd';
import { ArrowLeftOutlined, ExportOutlined } from '@ant-design/icons';
import { useAppStore } from '../store/AppContext';
import type { ViewKey } from '../types/api';

const PAGE_LABELS: Record<ViewKey, string> = {
  annto: '安得 · 数字化运营平台',
  hengan: '恒安 · 恒快发',
  konka: '敏思达 · 康佳 / 新飞',
  groups: '分群与模拟',
  tasks: '自动任务',
  records: '操作记录',
  accounts: '账号管理',
  alias: '仓库简称',
  policy: '业务规则',
  bot: '机器人与口令',
  init: '首次接管',
  data: '备份与迁移',
  confirm: '群发预览',
};

export const StagePlaceholderPage: React.FC<{ viewKey: ViewKey }> = ({ viewKey }) => {
  const { go } = useAppStore();
  const title = PAGE_LABELS[viewKey] || viewKey;

  return (
    <Card style={{ maxWidth: 680, margin: '32px auto', borderColor: '#cbd5e1' }}>
      <Result
        status="info"
        title={`${title} · 阶段 2 待迁移`}
        subTitle="当前为阶段 1「配色 C · 极简冷灰商务风」视觉样板，已完成整体外壳导航与安得平台页（普通中心 / 芜湖清水 / 右侧详情 / 群发预览）。确认安得页视觉与交互满意后，立即全量迁移其余平台与 9 个维护页。"
        extra={[
          <Button key="back" type="primary" icon={<ArrowLeftOutlined />} onClick={() => go('annto')}>
            回到安得视觉样板
          </Button>,
          <Button key="orig" icon={<ExportOutlined />} href={`/#${viewKey}`} target="_blank">
            在原版查看「{title}」
          </Button>,
        ]}
      />
    </Card>
  );
};
