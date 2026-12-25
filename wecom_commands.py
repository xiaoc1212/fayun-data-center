# -*- coding: utf-8 -*-
"""企业微信群聊/单聊口令解析器（纯函数模块，便于独立测试与扩展）。"""
import datetime
import re

DATE_FULL_RE = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?")
DATE_COMPACT_RE = re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)")
DATE_SHORT_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?(?!\d)")


def _mkdate(y, m, d):
    return datetime.date(int(y), int(m), int(d))


def parse_command_text(raw, today=None, help_text="", status_map=None, status_order=None):
    """解析企微 @机器人 发送的口令文本，返回结构化指令字典。"""
    status_map = status_map or {"10": "待到车", "20": "待装车", "40": "在途", "50": "抵达", "60": "待签收", "100": "完成"}
    status_order = status_order or ["待到车", "待装车", "在途", "抵达", "待签收", "完成"]
    text = (raw or "").replace("\u00a0", " ").replace("\u3000", " ").strip()
    while text.startswith("@"):
        parts = text.split(None, 1)
        text = parts[1].strip() if len(parts) > 1 else ""
    if not text:
        return {"type": "reply", "text": help_text}
    low = text.lower().strip()
    if low in ("帮助", "help", "?", "？", "口令") or low.startswith("帮助") or text == "怎么用":
        return {"type": "reply", "text": help_text}
    if low == "status" or text in ("状态", "查看状态", "运行状态"):
        return {"type": "status"}
    mb = re.match(r"^(?:绑定群|绑定到群|绑定|群名|群名称|设置群名|改群名)\s*[:：]?\s*(.+)$", text)
    if mb:
        nm = mb.group(1).strip().strip("「」\"'“”")
        if nm and nm not in ("当前群", "本群"):
            return {"type": "bind_route", "name": nm}
    if text in ("分群", "分群状态", "查看分群", "分群推送", "群绑定"):
        return {"type": "routes_status"}
    if any(k in text for k in ("设为默认群", "绑定群", "绑定当前群", "设为默认")):
        return {"type": "bind_group"}
    if any(k in text for k in ("刷新登录", "更新登录", "刷新凭据", "更新凭据", "刷新cookie", "刷新登录态")):
        return {"type": "refresh_cookie"}
    m = re.match(r"^(导出|发运数据|发运|拉取数据|拉数据|数据)", text)
    if not m:
        return {"type": "reply", "text": "未识别该口令。\n\n" + help_text}
    rest = text[m.end():].strip()

    include_pending = True
    for kw in ("仅已发车", "不含未发车", "只要已发车", "仅发车", "只看已发车"):
        if kw in rest:
            include_pending = False
            rest = rest.replace(kw, " ").strip()
            break
    if include_pending and any(kw in rest for kw in ("已发车",)):
        include_pending = False
        rest = rest.replace("已发车", " ").strip()

    today = today or datetime.date.today()
    start = end = None
    label = ""
    day_span = None
    if any(k in rest for k in ("今日", "今天", "当日")):
        start = end = today
        label = "今日"
    elif any(k in rest for k in ("昨日", "昨天")):
        start = end = today - datetime.timedelta(days=1)
        label = "昨日"
    elif any(k in rest for k in ("本周", "这周")):
        start = today - datetime.timedelta(days=today.weekday())
        end = today
        label = "本周"
    elif "上周" in rest:
        monday = today - datetime.timedelta(days=today.weekday() + 7)
        start = monday
        end = monday + datetime.timedelta(days=6)
        label = "上周"
    elif "本月" in rest:
        start = today.replace(day=1)
        end = today
        label = "本月"
    else:
        mn = re.search(r"(?:(?:近|最近|过去)\s*)?(\d+)\s*天", rest)
        if mn:
            n = max(1, min(120, int(mn.group(1))))
            start = today - datetime.timedelta(days=n - 1)
            end = today
            day_span = n
            label = "近%d天" % n
    if start is None:
        full = list(DATE_FULL_RE.finditer(rest))
        try:
            dates = [_mkdate(g.group(1), g.group(2), g.group(3)) for g in full]
        except ValueError:
            return {"type": "reply", "text": "日期无效，请检查后重试，例如：导出 2026-12-21 2026-12-23"}
        used = [g.group(0) for g in full]
        remainder = rest
        for u in used:
            remainder = remainder.replace(u, " ")
        if not dates:
            for g in DATE_COMPACT_RE.finditer(remainder):
                try:
                    dates.append(_mkdate(g.group(1), g.group(2), g.group(3)))
                except ValueError:
                    return {"type": "reply", "text": "日期无效，请检查后重试，例如：导出 2026-12-21 2026-12-23"}
                remainder = remainder.replace(g.group(0), " ")
        if not dates:
            for g in DATE_SHORT_RE.finditer(remainder):
                try:
                    dates.append(_mkdate(today.year, g.group(1), g.group(2)))
                except ValueError:
                    return {"type": "reply", "text": "日期无效，请检查后重试，例如：导出 12-21 12-23"}
        if dates:
            dates.sort()
            start, end = dates[0], dates[-1]
            label = "指定日期"
        else:
            start = end = today
            label = "今日"
    if start > end:
        return {"type": "reply", "text": "开始日期不能晚于结束日期。"}
    if (end - start).days > 120:
        return {"type": "reply", "text": "日期跨度请控制在 120 天以内。"}

    status_codes = []
    for scode, sname in status_map.items():
        if sname and sname in rest:
            status_codes.append(scode)
    want_all = any(k in rest for k in ("全部状态", "所有状态", "不限状态", "全部"))
    if want_all:
        status_codes = []
    elif not status_codes and day_span is not None:
        status_codes = ["40"]
    status_codes = sorted(set(status_codes), key=lambda c: status_order.index(status_map[c]))

    return {
        "type": "export",
        "start": start.strftime("%Y-%m-%d"),
        "end": end.strftime("%Y-%m-%d"),
        "includePending": include_pending,
        "label": label,
        "statusCodes": status_codes,
        "statusLabel": "、".join(status_map[c] for c in status_codes) if status_codes else "全部状态",
    }
