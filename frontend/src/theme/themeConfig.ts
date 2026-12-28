import type { ThemeConfig } from 'antd';

/**
 * 低饱和商务冷灰蓝主题（稳重、克制、耐看）
 * 全局与 9 个维护页沿用低饱和商务蓝 (#2A5C99)；三大业务平台 5 个分页在 global.css 通过 --k/--kd/--kl/--kb 实现低饱和分色。
 * 严格遵循铁律 9：蓝色主操作与选中、柔和松绿正常/完成、柔和琥珀提醒/待核对、柔和砖红错误/高风险。
 */
export const PALETTE_C = {
  primary: '#2A5C99',
  primaryHover: '#1E4678',
  primaryActive: '#173760',
  primarySoftBg: '#EEF4FA',
  primarySoftBorder: '#C4D6EA',

  canvas: '#F4F6F8',
  sidebar: '#F7F9FA',
  surface: '#FFFFFF',
  surfaceSubtle: '#F7F9FB',

  ink: '#1E293B',
  inkSecondary: '#3B4A5A',
  muted: '#64748B',
  border: '#E2E7ED',
  borderStrong: '#CBD5E0',

  success: '#1E6F56',
  successText: '#155843',
  successBg: '#EDF7F3',
  successBorder: '#B8DCD0',

  warning: '#B36415',
  warningText: '#8E4D0D',
  warningBg: '#FCF6EC',
  warningBorder: '#EDD3AA',

  error: '#B4322B',
  errorText: '#8F231D',
  errorBg: '#FCF0EF',
  errorBorder: '#EBC3C0',
} as const;

export const FONT_FAMILY =
  "'PingFang SC', 'Microsoft YaHei UI', 'Microsoft YaHei', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif";

export const antdThemeConfig: ThemeConfig = {
  token: {
    colorPrimary: PALETTE_C.primary,
    colorInfo: PALETTE_C.primary,
    colorSuccess: PALETTE_C.success,
    colorWarning: PALETTE_C.warning,
    colorError: PALETTE_C.error,
    colorTextBase: PALETTE_C.ink,
    colorTextSecondary: PALETTE_C.inkSecondary,
    colorTextTertiary: PALETTE_C.muted,
    colorBgLayout: PALETTE_C.canvas,
    colorBgContainer: PALETTE_C.surface,
    colorBorder: PALETTE_C.borderStrong,
    colorBorderSecondary: PALETTE_C.border,
    borderRadius: 6,
    borderRadiusLG: 8,
    borderRadiusSM: 4,
    fontFamily: FONT_FAMILY,
    fontSize: 13,
    controlHeight: 32,
    controlHeightSM: 26,
    controlHeightLG: 38,
    boxShadowSecondary: '0 4px 16px rgba(15, 23, 42, 0.08)',
  },
  components: {
    Button: {
      fontWeight: 500,
      primaryShadow: '0 1px 2px rgba(42, 92, 153, 0.18)',
      defaultBorderColor: PALETTE_C.borderStrong,
    },
    Segmented: {
      trackBg: '#E6ECF2',
      itemSelectedBg: '#FFFFFF',
      itemSelectedColor: PALETTE_C.primaryHover,
      itemColor: '#526273',
      itemHoverColor: PALETTE_C.ink,
    },
    Input: {
      activeBorderColor: PALETTE_C.primary,
      hoverBorderColor: '#94A3B8',
    },
    DatePicker: {
      activeBorderColor: PALETTE_C.primary,
      hoverBorderColor: '#94A3B8',
    },
    Tag: {
      borderRadiusSM: 4,
    },
    Pagination: {
      itemActiveBg: PALETTE_C.primarySoftBg,
    },
  },
};
