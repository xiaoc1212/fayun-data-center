import type { PlatformMetaItem } from '../types/api';

function pad(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

export function ymd(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function dayAgo(n: number): string {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return ymd(d);
}

export function nowStr(): string {
  const d = new Date();
  return `${ymd(d)} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function fmtNum(v: unknown, digits = 2): string {
  const n = Number(v || 0);
  return Number.isFinite(n) ? String(Number(n.toFixed(digits))) : '0';
}

export function md(t?: string): string {
  const s = String(t || '');
  return s.length >= 10 ? s.slice(5, 10) : s;
}

export function hm(t?: string): string {
  const s = String(t || '');
  return s.length >= 16 ? s.slice(11, 16) : '';
}

export function mdhm(t?: string): string {
  return `${md(t)} ${hm(t)}`.trim();
}

export function estimateLines(t: string): number {
  return Math.min(
    26,
    String(t)
      .split('\n')
      .reduce((acc, line) => acc + Math.max(1, Math.ceil(line.replace(/[\x00-\xff]{2}/g, '一').length / 22)), 0) + 1,
  );
}

export function whenText(m?: PlatformMetaItem): string {
  if (!m || m.empty !== false) return '尚未获取';
  const at = m.exportedAt || m.queriedAt || '';
  if (!at) return '尚未获取';
  const start = String(m.start || '').slice(0, 10);
  const end = String(m.end || '').slice(0, 10);
  const rangePart = start === end ? start : `${start} 至 ${end}`;
  return `${rangePart} · 获取于 ${mdhm(at)}`;
}

export function validateDateRange(from: string, to: string, maxDays = 120): string {
  if (!from || !to) return '当前条件不成立：请选择开始日期和结束日期。';
  if (from > to) return `当前条件不成立：开始日期（${from}）不能晚于结束日期（${to}），请重新选择。`;
  const days = Math.round((new Date(`${to}T00:00:00`).getTime() - new Date(`${from}T00:00:00`).getTime()) / 86400000) + 1;
  if (days > maxDays) return `当前条件不成立：日期跨度 ${days} 天超过了上限（${maxDays} 天），请缩小范围。`;
  return '';
}
