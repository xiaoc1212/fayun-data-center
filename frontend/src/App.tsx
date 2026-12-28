import React from 'react';
import { Alert, App as AntdApp, ConfigProvider } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { antdThemeConfig } from './theme/themeConfig';
import { AppProvider, useAppStore } from './store/AppContext';
import { AppShell } from './components/AppShell';
import { AnntoPage } from './pages/AnntoPage';
import { HenganPage } from './pages/HenganPage';
import { KonkaPage } from './pages/KonkaPage';
import { SendPreviewPage } from './pages/SendPreviewPage';
import { GroupsPage } from './pages/GroupsPage';
import { TasksPage } from './pages/TasksPage';
import { RecordsPage } from './pages/RecordsPage';
import { AccountsPage } from './pages/AccountsPage';
import { AliasPage } from './pages/AliasPage';
import { PolicyPage } from './pages/PolicyPage';
import { BotPage } from './pages/BotPage';
import { InitPage } from './pages/InitPage';
import { DataPage } from './pages/DataPage';

const MainRouter: React.FC = () => {
  const { view, oldService } = useAppStore();

  if (oldService) {
    return (
      <Alert
        type="warning"
        showIcon
        message="页面已更新，请重启操作台服务后刷新本页，以使用按基地获取和手动导出。"
      />
    );
  }

  switch (view) {
    case 'annto':
      return <AnntoPage />;
    case 'hengan':
      return <HenganPage />;
    case 'konka':
      return <KonkaPage />;
    case 'confirm':
      return <SendPreviewPage />;
    case 'groups':
      return <GroupsPage />;
    case 'tasks':
      return <TasksPage />;
    case 'records':
      return <RecordsPage />;
    case 'accounts':
      return <AccountsPage />;
    case 'alias':
      return <AliasPage />;
    case 'policy':
      return <PolicyPage />;
    case 'bot':
      return <BotPage />;
    case 'init':
      return <InitPage />;
    case 'data':
      return <DataPage />;
    default:
      return <AnntoPage />;
  }
};

export const App: React.FC = () => (
  <ConfigProvider locale={zhCN} theme={antdThemeConfig}>
    <AntdApp>
      <AppProvider>
        <AppShell>
          <MainRouter />
        </AppShell>
      </AppProvider>
    </AntdApp>
  </ConfigProvider>
);
