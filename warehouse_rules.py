# -*- coding: utf-8 -*-
"""收货地址归一化、城市提取与仓库简称引擎（独立规则模块）。

内置 106 条对照表已拆出到同目录 warehouse_rules.json：
- 新增或修正仓库简称只需维护 warehouse_rules.json（或通过 SQLite 自定义规则表在线添加），不再修改 server.py；
- 保持 100% 兼容原有所有导出常量名与 dest_shortname() 函数签名。
"""
import json
import os
import re

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RULES_JSON_PATH = os.path.join(BASE_DIR, "warehouse_rules.json")

_CUSTOM_RULES_PROVIDER = None


def set_custom_rules_provider(fn):
    """注册自定义规则读取函数（返回启用中的自定义规则字典列表，如 LEDGER.list_custom_rules）。"""
    global _CUSTOM_RULES_PROVIDER
    _CUSTOM_RULES_PROVIDER = fn


def clean(val):
    if val is None:
        return ""
    return str(val).strip()


def _norm_addr(a):
    """收货地址归一化：去空白与「中国」前缀，避免同一地址两种写法被拆成两组。"""
    s = re.sub(r"\s+", "", clean(a))
    if s.startswith("中华人民共和国"):
        s = s[len("中华人民共和国"):]
    elif s.startswith("中国"):
        s = s[2:]
    return s


def simplify_receiver_name(nm):
    """客户长名简化：去掉「股份有限公司 / 有限责任公司 / 有限公司」等后缀。"""
    s = clean(nm)
    for suf in ("股份有限公司", "有限责任公司", "有限公司"):
        if s.endswith(suf) and len(s) > len(suf):
            return s[:-len(suf)]
    return s


def short_delivery_addr(addr):
    """多客户共用的送货地：地址取最后一个「街道/镇」之后的简称（如 北宫街殷大路美的物流园）。"""
    s = _norm_addr(addr)
    m = None
    for mm in re.finditer(r"(街道|镇|乡|苏木)", s):
        m = mm
    if m and m.end() < len(s):
        return s[m.end():]
    return s


_PROVINCE_RE = re.compile(
    r"(北京市|天津市|上海市|重庆市|河北省|山西省|辽宁省|吉林省|黑龙江省|江苏省|浙江省|安徽省|福建省|江西省|山东省|河南省|湖北省|湖南省|广东省|海南省|四川省|贵州省|云南省|陕西省|甘肃省|青海省|台湾省|"
    r"内蒙古自治区|广西壮族自治区|西藏自治区|宁夏回族自治区|新疆维吾尔自治区)")
_DIRECT_CITIES = ("北京", "天津", "上海", "重庆")


def delivery_city(addr):
    """送货地址「省后面的城市」：如 中国江西省宜春市高安市… → 宜春；直辖市取市名（北京/上海…）；自治区取地级市。"""
    s = _norm_addr(addr)
    if not s:
        return ""
    s = re.sub(r"[/\\|]+", "", s)
    m = _PROVINCE_RE.search(s)
    if m:
        pv = m.group(1)
        core = pv.rstrip("省市")
        if core in _DIRECT_CITIES:
            return core
        tail = s[m.end():]
        tail = re.sub(r"^(省直辖县级行政区划|自治区直辖县级行政区划|直辖县级行政区划|市辖区)", "", tail)
        mm = re.match(r"([\u4e00-\u9fa5]{2,8}?)(市|地区|自治州|盟|县|区|旗)", tail)
        if mm:
            nm = mm.group(1)
            if mm.group(2) == "自治州":
                short = re.sub(
                    r"(?:布依|苗|土家|朝鲜|傣|彝|藏|羌|哈尼|壮|回|蒙古|白|傈僳|景颇|侗|黎|瑶|畲|水|仡佬|满|锡伯|哈萨克|柯尔克孜|拉祜|佤|纳西|布朗|普米|怒|独龙|基诺|德昂|阿昌|保安|东乡|裕固|撒拉|土|达斡尔|鄂温克|鄂伦春|赫哲|门巴|珞巴|高山)族.*$",
                    "", nm)
                return short or nm
            return nm
        mm = re.match(r"([\u4e00-\u9fa5]{2,4})", tail)
        return mm.group(1) if mm else ""
    mm = re.match(r"([\u4e00-\u9fa5]{2,8}?)(市|地区|自治州|盟)", s)
    return mm.group(1) if mm else ""


def _norm_dest_text(s):
    """送货地址用于匹配简称的归一化：去空白、统一括号/逗号/冒号、截掉「临仓…」补充说明。"""
    s = re.sub(r"\s+", "", clean(s))
    for a, b in (("（", "("), ("）", ")"), ("，", ","), ("；", ";"), ("：", ":")):
        s = s.replace(a, b)
    s = re.split(r"临仓", s)[0]
    return s


def _deser_rules(items):
    out = []
    for r in items or []:
        d = dict(r)
        for k in ("all", "any", "recv", "recvAll", "none"):
            if k in d and isinstance(d[k], list):
                d[k] = tuple(d[k])
        out.append(d)
    return out


def _load_rules_file(path=None):
    cands = []
    if path:
        cands.append(path)
    data_dir = os.environ.get("CONSOLE_DATA_DIR") or ""
    if data_dir:
        cands.append(os.path.join(data_dir, "warehouse_rules.json"))
    cands.append(RULES_JSON_PATH)
    p = next((x for x in cands if x and os.path.isfile(x)), None)
    if not p:
        return [], [], [], []
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f) or {}
    return (
        _deser_rules(data.get("dest_shortname_rules")),
        _deser_rules(data.get("bingxi_shortname_rules")),
        _deser_rules(data.get("wuhu_shortname_rules")),
        _deser_rules(data.get("customer_hub_rules")),
    )


DEST_SHORTNAME_RULES, BINGXI_SHORTNAME_RULES, WUHU_SHORTNAME_RULES, CUSTOMER_HUB_RULES = _load_rules_file()


def reload_rules(path=None):
    """热重载外部 warehouse_rules.json，无需重启代码修改即可生效。"""
    global DEST_SHORTNAME_RULES, BINGXI_SHORTNAME_RULES, WUHU_SHORTNAME_RULES, CUSTOMER_HUB_RULES
    d, b, w, c = _load_rules_file(path)
    DEST_SHORTNAME_RULES[:] = d
    BINGXI_SHORTNAME_RULES[:] = b
    WUHU_SHORTNAME_RULES[:] = w
    CUSTOMER_HUB_RULES[:] = c
    return {"dest": len(d), "bingxi": len(b), "wuhu": len(w), "hub": len(c)}


BINGXI_CAT_KEYWORDS = ("洗衣机", "冰箱")
WEIFANG_CHUANHUA_ADDR_KW = ("传化", "东风西街10806", "3号仓安德仓")

DEST_BRAND_SUFFIXES = [
    ("唯品会", ("唯品会",)),
    ("京配", ("京配",)),
    ("京东", ("京东", "亚洲一号", "亚一")),
    ("苏宁", ("苏宁",)),
    ("菜鸟", ("菜鸟",)),
    ("天猫", ("天猫",)),
    ("五星", ("五星",)),
]

RECV_CHANNEL_RULES = [
    ("唯品会", ("唯品会",)),
    ("五星", ("五星",)),
    ("京配", ("京配",)),
    ("京东", ("京东",)),
    ("苏宁", ("苏宁",)),
    ("菜鸟", ("菜鸟",)),
    ("菜鸟", ("天猫正品",)),
    ("菜鸟", ("电商",)),
]
_RECV_CHANNEL_BLOCK = ("家电", "电子商务")

CENTER_ADDR_KEYWORDS = ("安得", "美安", "大库", "中心仓")
HENGAN_ADDR_KEYWORDS = ("恒安",)
HOME_APP_CAT_KEYWORDS = ("厨热", "空调", "洗衣机", "冰箱", "热水器", "家电", "冷柜", "洗碗机")


def _is_external_hengan_cat(cat):
    c = clean(cat)
    return not any(k in c for k in HOME_APP_CAT_KEYWORDS)


def _recv_channel(text):
    t = clean(text)
    if not t:
        return ""
    for name, kws in RECV_CHANNEL_RULES:
        for k in kws:
            if k not in t:
                continue
            if k == "电商" and any(b in t for b in _RECV_CHANNEL_BLOCK):
                continue
            return name
    return ""


def _is_center_label(lab):
    lab = clean(lab)
    if not lab:
        return False
    if "中心仓" in lab or "大库" in lab:
        return True
    return lab.endswith("安得") or lab.endswith("传化")


def _match_custom_warehouse_rule(s, rtext, city, site):
    if _CUSTOM_RULES_PROVIDER is None:
        return None
    try:
        customs = _CUSTOM_RULES_PROVIDER() or []
    except Exception:
        customs = []
    if not customs:
        return None
    site_s = clean(site)
    for cr in customs:
        scope = clean(cr.get("scope")) or "all"
        if scope == "wuhu" and "芜湖" not in site_s:
            continue
        if scope not in ("all", "wuhu") and scope not in site_s:
            continue
        rcity = clean(cr.get("city"))
        if rcity and city != rcity:
            continue
        all_kws = [_norm_dest_text(k) for k in re.split(r"[,，;；\s]+", str(cr.get("all_kw") or "")) if k.strip()]
        any_kws = [_norm_dest_text(k) for k in re.split(r"[,，;；\s]+", str(cr.get("any_kw") or "")) if k.strip()]
        recv_kws = [_norm_dest_text(k) for k in re.split(r"[,，;；\s]+", str(cr.get("recv_kw") or "")) if k.strip()]
        if all_kws and any(k not in s for k in all_kws):
            continue
        if any_kws and not any(k in s for k in any_kws):
            continue
        if recv_kws and not any(k in rtext for k in recv_kws):
            continue
        if not (all_kws or any_kws or recv_kws or rcity):
            continue
        return cr
    return None


def dest_shortname(addr, city=None, receivers=None, site=None, cat=None):
    """送货地址（可附收货客户名称/服务平台）→ 公司内部仓库简称。"""
    s = _norm_dest_text(addr)
    rtext = _norm_dest_text(" ".join(clean(x) for x in (receivers or []) if clean(x)))
    city = clean(city) or delivery_city(addr)
    if not s:
        return (city + "客户") if city else ""
    custom_hit = _match_custom_warehouse_rule(s, rtext, city, site)
    if custom_hit is not None:
        return clean(custom_hit.get("name"))
    if city and _is_external_hengan_cat(cat) and any(k in s for k in HENGAN_ADDR_KEYWORDS):
        rcvs = []
        for x in (receivers or []):
            nm = simplify_receiver_name(x)
            if nm and nm not in rcvs:
                rcvs.append(nm)
        if len(rcvs) == 1:
            return rcvs[0]
        return city + "客户"
    c_low = clean(cat)
    if city == "潍坊" and c_low and any(k in c_low for k in BINGXI_CAT_KEYWORDS) and any(k in s for k in WEIFANG_CHUANHUA_ADDR_KW):
        return "潍坊中心仓"
    rules = CUSTOMER_HUB_RULES + DEST_SHORTNAME_RULES + BINGXI_SHORTNAME_RULES
    wuhu = "芜湖" in clean(site)
    if wuhu:
        rules = WUHU_SHORTNAME_RULES + rules
    n_wuhu = len(WUHU_SHORTNAME_RULES) if wuhu else 0
    base, src = None, ""
    for idx, rule in enumerate(rules):
        if rule.get("city") and city != rule["city"]:
            continue
        if any(k not in s for k in (rule.get("all") or ())):
            continue
        if any(k not in rtext for k in (rule.get("recvAll") or ())):
            continue
        any_kw = rule.get("any") or ()
        if any_kw and not any(k in s for k in any_kw):
            continue
        recv_any = rule.get("recv") or ()
        if recv_any and not any(k in rtext for k in recv_any):
            continue
        if any(k in s for k in (rule.get("none") or ())):
            continue
        base = rule["name"]
        src = "wuhu" if idx < n_wuhu else "rule"
        break
    if base is None and city:
        for suffix, kws in DEST_BRAND_SUFFIXES:
            if any(k in s for k in kws):
                base, src = city + suffix, "brand"
                break
    if base is None and city:
        if any(k in s for k in CENTER_ADDR_KEYWORDS):
            base, src = city + "中心仓", "center"
        else:
            base, src = city + "客户", "fallback"
    if base is None:
        return city
    ch = _recv_channel(rtext) if city else ""
    if ch and src != "wuhu":
        if src in ("center", "fallback") or _is_center_label(base) or (src == "brand" and not base.endswith(ch)):
            return city + ch
    return base
