"""按当前选择生成独立报表。只读查询快照，不参与自动归档或发送去重。"""
import datetime
import os
import tempfile
from uuid import uuid4

from excel_exporter import DEFAULT_COLUMNS, write_xlsx

NAMES = {"annto": "安得", "hengan": "恒安", "konka": "康佳新飞"}


def konka_row(r):
    customers = r.get("客户", [])
    return dict(r, 日期=r.get("发车时间") or r.get("装车时间") or r.get("建单时间"),
                服务平台=r.get("发货仓库"), 毛重=r.get("重量"), cp单号=r.get("单号"),
                客户="、".join(c.get("客户", "") for c in customers),
                收货地址="；".join(c.get("地址", "") for c in customers),
                运单号="、".join(no for c in customers for no in (c.get("运单号") or [])),
                品类="、".join(r.get("品类") or []),
                发车判定="已发车" if r.get("_stage") == "departed" else "待确认",
                说明=r.get("_note", ""))


def export_excel_only(state, revision, directory):
    """佛山这类「只写本地 Excel」的中心：页面不展示车辆，单独导出全部已取回的单。"""
    rows = state.get("excelOnlySummaryRows") or []
    if not rows:
        raise ValueError("这次取回的数据里没有只写 Excel 的车")
    keyed = [dict(r, _key="E|%d" % i) for i, r in enumerate(rows)]
    only = dict(state, summaryRows=keyed, detailRows=state.get("excelOnlyDetailRows") or [], pendingRows=[])
    label = "_".join(sorted({r.get("服务平台") or "" for r in rows}))
    return export_selection("annto", only, [r["_key"] for r in keyed], revision, directory, label)


def export_selection(platform, state, keys, revision, directory, label=""):
    if not isinstance(keys, list) or not keys or not all(isinstance(k, str) and k for k in keys):
        raise ValueError("请选择要导出的车辆")
    stamp = state.get("revision") or state.get("exportedAt") or state.get("queriedAt")
    if not stamp or revision != stamp:
        raise ValueError("查询结果已经更新，请刷新后重新选择")
    selected = set(keys)
    available = list(state.get("rows" if platform == "konka" else "summaryRows", []))
    if platform == "annto":
        available += state.get("pendingRows", [])      # 还没发车的车只能看和手动导出
    rows = [r for r in available if r.get("_key") in selected]
    if len(rows) != len(selected) or {r["_key"] for r in rows} != selected:
        raise ValueError("部分车辆已变化或重复，请重新查询")
    if any(r.get("_stale") for r in rows):
        raise ValueError("包含查询失败的旧数据，请重新查询或取消勾选")
    columns = list(DEFAULT_COLUMNS)
    if platform == "konka":
        rows = [konka_row(r) for r in rows]
        details = rows
        columns += ["账号", "系统状态", "发车判定", "发车时间", "装车时间", "建单时间", "运单号", "客户", "品类",
                    "计划台数", "计划体积", "说明"]
    elif platform == "hengan":
        details = [d for d in state.get("detailRows", []) if d.get("_tripKey") in selected]
        status = {r["_key"]: r.get("_logiState") for r in rows}
        rows = [dict(r, 物流状态=status[r["_key"]]) for r in rows]
        details = [dict(d, 物流状态=status[d["_tripKey"]]) for d in details]
        columns += ["物流状态", "开单台数", "开单体积", "开单毛重"]
    else:
        vehicles = {(r.get("车牌号"), r.get("_trip")) for r in rows}
        details = [d for d in state.get("detailRows", []) + state.get("pendingDetailRows", [])
                   if (d.get("车牌号"), d.get("_trip")) in vehicles]
        def decorate(r):
            return dict(r, 物流状态=r.get("_status"), 账号=r.get("_accountName"), 装货车牌=r.get("_ocrPlate"),
                        建单时间=r.get("_createdAt", ""))
        rows, details = list(map(decorate, rows)), list(map(decorate, details))
        columns += ["物流状态", "账号", "装货车牌"]
        if any(r.get("_pendingOnly") for r in rows):
            columns.append("建单时间")                 # 未发车的单没有确认时间

    os.makedirs(directory, exist_ok=True)
    filename = "%s_手动导出_%s_%s.xlsx" % (
        NAMES[platform] + ("_" + label if label else ""), datetime.datetime.now().strftime("%Y%m%d_%H%M%S"), uuid4().hex[:8])
    path = os.path.join(directory, filename)
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    os.close(fd)
    try:
        write_xlsx(tmp, rows, details, columns=columns, manual=platform)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return {"ok": True, "path": path, "count": len(rows), "fileName": filename}
