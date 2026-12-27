"""手动查询缓存。只替换同一日期窗口内完整取得的来源，包括成功的空结果。"""
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4


# 当前请求内生效，不改全局账号开关，也不影响并行的自动任务。
annto_request = ContextVar("annto_request", default=None)


@contextmanager
def annto_selection(keys):
    token = annto_request.set({"keys": tuple(keys), "history": None, "results": {}})
    try:
        yield
    finally:
        annto_request.reset(token)


def merge_scopes(previous, current, results, row_field, owner_field, time_field, known):
    same = (previous.get("start"), previous.get("end")) == (current["start"], current["end"])
    old = previous if same else {}
    # 兼容旧版无分区时间的缓存。曾经报错的旧结果不能标成正常。
    meta = {r["key"]: r for r in old.get("scopeResults", [])}
    if not meta:
        legacy = {r["key"]: r for r in old.get("results", [])}
        for key in old.get("baseKeys") or known:
            if key in legacy or any(r.get(owner_field) == key for r in old.get(row_field, [])):
                meta[key] = dict(legacy.get(key) or {
                    "key": key, "ok": not old.get("errors"),
                    "message": "上次查询不完整" if old.get("errors") else "",
                }, updatedAt=old.get(time_field, ""))

    replaced = set()
    for result in results:
        key = result["key"]
        updated = meta.get(key, {}).get("updatedAt", "")
        if result["ok"]:
            replaced.add(key)
            updated = current[time_field]
        meta[key] = dict(result, updatedAt=updated)

    retained = [r for r in old.get(row_field, [])
                if r.get(owner_field) in known and r[owner_field] not in replaced]
    rows = list(current[row_field]) + retained
    for row in rows:
        info = meta[row[owner_field]]
        row["_stale"] = not info["ok"]
        row["_updatedAt"] = info["updatedAt"]
    merged = dict(current, revision=uuid4().hex, scopeResults=[meta[k] for k in known if k in meta],
                  refreshedCount=len(current[row_field]))
    merged[row_field] = rows
    merged["coverageComplete"] = all(meta.get(k, {}).get("ok") for k in known)
    return merged, retained


def merge_annto(previous, current, known):
    """安得先完成单次归趟、明细和齐套检查，再合并同一查询条件下的其他账号。"""
    from collections import Counter, defaultdict

    def window(st):
        return (st.get("start"), st.get("end"), st.get("includePending", True), st.get("paramExtra") or {},
                bool(st.get("workspace")))

    old = previous if window(previous) == window(current) else {}
    results = [dict(r, key=r["id"]) for r in current["accountResults"]]
    if not results:
        return current
    if old and not old.get("scopeResults"):
        old = dict(old, results=[dict(r, key=r["id"]) for r in old.get("accountResults", [])])
    merged, retained = merge_scopes(old, current, results, "summaryRows", "_accountId", "exportedAt", known)
    replaced = {r["key"] for r in results if r["ok"]}
    # v3.79 的明细索引使用车牌和趟次。同车在不同账号独立查询时，趟次可能从 0 重复编号。
    def trip(row):
        return row.get("车牌号"), row.get("_trip")

    def owner(row):
        return row.get("_accountId")

    if old and replaced != set(known):
        owners = defaultdict(set)
        for d in old.get("detailRows", []):
            owners[trip(d)].add(owner(d))
        if any(ids & replaced and ids - replaced for ids in owners.values()):
            raise ValueError("原车次包含两个账号的单据，请选择全部账号查询，避免拆分整车")

    kept = {trip(r) for r in retained}
    new_details = list(current["detailRows"])
    old_details = [d for d in old.get("detailRows", []) if trip(d) in kept]
    kept_pending = [d for d in old.get("pendingDetailRows", []) if owner(d) not in replaced]
    existing = {d.get("cp单号") for d in old_details + kept_pending if d.get("cp单号")}
    if any(d.get("cp单号") in existing for d in new_details + current.get("pendingDetailRows", [])):
        raise ValueError("同一单据出现在不同账号，请选择全部账号重新查询")
    used = kept | {trip(r) for r in current["summaryRows"]}
    remap = {}
    for plate, number in kept & {trip(r) for r in current["summaryRows"]}:
        index = 0
        while (plate, index) in used:
            index += 1
        remap[(plate, number)] = index
        used.add((plate, index))
    for row in current["summaryRows"] + new_details:
        if trip(row) in remap:
            row["_trip"] = remap[trip(row)]
    merged["detailRows"] = new_details + old_details
    for field in ("excelOnlySummaryRows", "excelOnlyDetailRows"):
        merged[field] = list(current.get(field, [])) + [
            r for r in old.get(field, []) if owner(r) in known and owner(r) not in replaced]
    if merged.get("workspace"):
        for field in ("pendingRows", "pendingDetailRows"):
            merged[field] = list(current.get(field, [])) + [
                r for r in old.get(field, []) if owner(r) in known and owner(r) not in replaced]
    rows, details = merged["summaryRows"], merged["detailRows"]
    meta = {r["key"]: r for r in merged["scopeResults"]}
    for detail in details + (merged.get("pendingRows", []) + merged.get("pendingDetailRows", [])
                             + merged["excelOnlySummaryRows"] + merged["excelOnlyDetailRows"]):
        detail["_stale"] = not meta.get(owner(detail), {}).get("ok")
    merged["accountErrors"] = [r.get("name", r["key"]) + "：" + r.get("message", "查询失败")
                               for r in merged["scopeResults"] if not r["ok"]]
    if retained:
        stats = dict(current["stats"])
        stats.update(orders=len(details), vehicles=len({r["车牌号"] for r in rows}),
                     qty=sum(r["台数"] for r in details), volume=round(sum(r["体积"] for r in details), 4),
                     gross=round(sum(r["毛重"] for r in details), 3),
                     pendingOrders=sum(not r["日期"] for r in details),
                     pendingVehicles=len({r["车牌号"] for r in rows} - {r["车牌号"] for r in rows if r["日期"]}),
                     sites=len({r["服务平台"] for r in rows if r["服务平台"]}))
        stats.pop("cities", None)  # 旧缓存只保留完整地址，无法可靠重算城市数量
        merged["stats"] = stats
        counts = Counter(r.get("_status") for r in details)
        merged["statusCounts"] = [{"name": name, "count": count} for name, count in counts.items() if name]
    return merged
