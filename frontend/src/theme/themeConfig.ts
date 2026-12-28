import type { ThemeConfig } from 'antd';

/**
 * 配色 C · Vben 5 极简冷灰商务风
 * 柔灰侧栏 (#F8FAFC) + 靛蓝主色 (#2563EB) + 高清晰度表格线条 (#E2E8F0 / #CBD5E1)
 * 严格遵循铁律 9：蓝色主操作与选中、绿色正常/完成、橙色提醒/待核对、红色错误/高风险
 */
export const PALETTE_C = {
  primary: '#2563EB',
  primaryHover: '#1D4ED8',
  primaryActive: '#1E40AF',
  primarySoftBg: '#EFF6FF',
  primarySoftBorder: '#BFDBFE',

  canvas: '#F1F5F9',
  sidebar: '#F8FAFC',
  surface: '#FFFFFF',
  surfaceSubtle: '#F8FAFC',

  ink: '#0F172A',
  inkSecondary: '#334155',
  muted: '#64748B',
  border: '#E2E8F0',
  borderStrong: '#CBD5E1',

  success: '#059669',
  successText: '#047857',
  successBg: '#ECFDF5',
  successBorder: '#A7F3D0',

  warning: '#D97706',
  warningText: '#B45309',
  warningBg: '#FFFBEB',
  warningBorder: '#FDE68A',

  error: '#DC2626',
  errorText: '#B91C1C',
  errorBg: '#FEF2F2',
  errorBorder: '#FECACA',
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
      primaryShadow: '0 1px 2px rgba(37, 99, 235, 0.22)',
      defaultBorderColor: PALETTE_C.borderStrong,
    },
    Segmented: {
      trackBg: '#E2E8F0',
      itemSelectedBg: '#FFFFFF',
      itemSelectedColor: PALETTE_C.primaryHover,
      itemColor: '#475569',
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
