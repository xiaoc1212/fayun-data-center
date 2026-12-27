"""按当前选择生成独立报表。只读查询快照，不参与自动归档或发送去重。"""
import datetime
import os
import tempfile
from uuid import uuid4

import konka_units
from excel_exporter import DEFAULT_COLUMNS, write_sheets, write_xlsx

NAMES = {"annto": "安得", "hengan": "恒安", "konka": "敏思达"}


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
    if platform == "konka":
        raise ValueError("敏思达请用 export_konka 导出")
    selected = set(keys)
    available = list(state.get("summaryRows", []))
    if platform == "annto":
        available += state.get("pendingRows", [])      # 还没发车的车只能看和手动导出
    rows = [r for r in available if r.get("_key") in selected]
    if len(rows) != len(selected) or {r["_key"] for r in rows} != selected:
        raise ValueError("部分车辆已变化或重复，请重新查询")
    if any(r.get("_stale") for r in rows):
        raise ValueError("包含查询失败的旧数据，请重新查询或取消勾选")
    columns = list(DEFAULT_COLUMNS)
    if platform == "hengan":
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

    path, filename = save(platform, label, directory, lambda tmp: write_xlsx(tmp, rows, details, columns=columns, manual=platform))
    return {"ok": True, "path": path, "count": len(rows), "fileName": filename}


def export_konka(state, confirmed, keys, revision, directory):
    """敏思达：待发计划导出排车表，发运记录按合好的车导出。勾选以行为单位，同车和同目的地不能拆开。"""
    if revision != (state.get("revision") or state.get("queriedAt")) or not revision:
        raise ValueError("获取结果已经更新，请刷新后重新选择")
    chosen = konka_units.pick(konka_units.plans(state) + konka_units.records(state, confirmed), keys)
    plan = chosen[0]["page"] == "plan"
    sheets = konka_units.plan_sheets(chosen, state) if plan else konka_units.record_sheets(chosen)
    path, filename = save("konka", "排车表" if plan else "发运记录", directory, lambda tmp: write_sheets(tmp, sheets))
    return {"ok": True, "path": path, "count": len(sheets[0][2]), "fileName": filename}


def save(platform, label, directory, write):
    os.makedirs(directory, exist_ok=True)
    filename = "%s_手动导出_%s_%s.xlsx" % (
        NAMES[platform] + ("_" + label if label else ""), datetime.datetime.now().strftime("%Y%m%d_%H%M%S"), uuid4().hex[:8])
    path = os.path.join(directory, filename)
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    os.close(fd)
    try:
        write(tmp)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return path, filename
