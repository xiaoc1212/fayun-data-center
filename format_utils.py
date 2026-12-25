# -*- coding: utf-8 -*-
"""通用文本、时间、数字格式化工具模块（跨平台复用，无全局状态依赖）。"""
import re


def clean(value):
    return "" if value is None else str(value).strip()


def date_part(dt):
    dt = clean(dt)
    return dt[:10] if len(dt) >= 10 else dt


def minute_part(dt):
    """日期 + 时分（精确到分钟）：用于「日期」列展示司机最终生成在途（发车）的时间。"""
    dt = clean(dt).replace("T", " ")
    if len(dt) >= 16:
        return dt[:16]
    return dt[:10] if len(dt) >= 10 else dt


def latest_stamp_text(value):
    """同一车有多个 CP 时间时只取最后一次（最新）的时间文本（兼容旧的「、」连接格式）。"""
    parts = [p.strip() for p in re.split(r"[、,，;；]+", str(value or "")) if p.strip()]
    return max(parts) if parts else ""


def uniq_join(values, sep):
    out = []
    for v in values:
        v = clean(v)
        if v and v not in out:
            out.append(v)
    return sep.join(out)


def fmt_num(value, nd):
    try:
        f = float(value or 0)
    except Exception:
        return ""
    if nd == 0:
        return str(int(round(f)))
    s = ("%." + str(nd) + "f") % f
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def fmt_int(n):
    try:
        return "{:,}".format(int(round(float(n or 0))))
    except Exception:
        return str(n)


def fmt_vol(v):
    s = fmt_num(v, 4)
    try:
        ip, _, dp = s.partition(".")
        ip = "{:,}".format(int(ip or 0))
        return ip + ("." + dp if dp else "")
    except Exception:
        return s


def split_wh_names(value):
    """把安得 whNames（逗号拼接的仓库名）或列表整理成去重后的仓库名列表（保持出现顺序）。"""
    if isinstance(value, (list, tuple)):
        parts = [clean(x) for x in value]
    else:
        parts = [clean(x) for x in re.split(r"[,，;；、]+", str(value or ""))]
    out = []
    for p in parts:
        if p and p not in out:
            out.append(p)
    return out
