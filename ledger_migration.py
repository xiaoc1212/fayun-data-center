# -*- coding: utf-8 -*-
"""跨电脑迁移与同事旧发送历史导入工具（命令行 + API 共用）。

设计原则：
1. 导出迁移包（.zip）只包含脱敏后的发送账本（ledger.db、sent_history.json、hengan/history.json、
   driver_plate_fix.json）及自定义仓库规则，绝不包含任何账号密码、Cookie、Token 或企微密钥；
2. 导入支持两种来源：
   - 同事旧电脑的 .cache 目录（或单个 sent_history.json / hengan/history.json / driver_plate_fix.json）；
   - 本工具导出的迁移 .zip 包；
3. 导入前自动先给当前账本做一次备份，采用「无损合并」（不冲掉本机已有新记录），并同步写入 SQLite 与镜像 JSON；
4. 验收目标：新电脑导入后，已发过的车辆 100% 识别为「已发送」，绝不会变成「未发送」。

命令行用法：
  python ledger_migration.py export [输出zip路径]
  python ledger_migration.py import <同事.cache目录或迁移zip路径> [--dry-run]
"""
import argparse
import datetime
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile

import runtime_env
from ledger_db import LedgerDB

MIGRATION_FILES = [
    (".cache/ledger.db", "ledger.db"),
    (".cache/sent_history.json", "sent_history.json"),
    (".cache/driver_plate_fix.json", "driver_plate_fix.json"),
    (".cache/hengan/history.json", "hengan/history.json"),
    (".cache/konka/sent_history.json", "konka/sent_history.json"),
    ("warehouse_rules.json", "warehouse_rules.json"),
]


def _read_json_file(path):
    if not path or not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _merge_dict_records(base, incoming):
    """无损合并两条发送记录字典：保留较早的首次发送时间与较大发送次数，补充缺失的 plate/plateRepostAt 等字段。"""
    merged = dict(base or {})
    added = 0
    updated = 0
    for k, v in (incoming or {}).items():
        if not isinstance(v, dict):
            continue
        if k not in merged or not isinstance(merged.get(k), dict):
            merged[k] = dict(v)
            added += 1
        else:
            cur = dict(merged[k])
            changed = False
            for fk, fv in v.items():
                if not fv:
                    continue
                if fk == "sendCount":
                    nv = max(int(cur.get("sendCount") or 0), int(fv or 0))
                    if nv != cur.get("sendCount"):
                        cur["sendCount"] = nv
                        changed = True
                elif fk == "sentAt":
                    old_t = str(cur.get("sentAt") or "")
                    new_t = str(fv or "")
                    if not old_t or (new_t and new_t < old_t):
                        cur["sentAt"] = new_t
                        changed = True
                elif fk == "lastSentAt":
                    old_t = str(cur.get("lastSentAt") or "")
                    new_t = str(fv or "")
                    if new_t > old_t:
                        cur["lastSentAt"] = new_t
                        changed = True
                elif not cur.get(fk):
                    cur[fk] = fv
                    changed = True
            if changed:
                merged[k] = cur
                updated += 1
    return merged, added, updated


def export_migration_bundle(data_dir=None, out_path=None):
    """打包脱敏的发送账本与仓库规则迁移 zip（绝不含 Cookie、Token、账号密码、企微密钥）。"""
    ddir = os.path.abspath(data_dir or runtime_env.DATA_DIR)
    cdir = os.path.join(ddir, ".cache")
    if not out_path:
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_dir = os.path.join(ddir, "导出")
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, "账本迁移包_%s.zip" % stamp)
    out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    # 先对 SQLite 做一致性热备份，确保 WAL 里的最新提交全进快照
    tmp = tempfile.mkdtemp(prefix="ledger-export-")
    included = []
    try:
        db_src = os.path.join(cdir, "ledger.db")
        if os.path.isfile(db_src):
            snap = os.path.join(tmp, "ledger.db")
            src_c = sqlite3.connect(db_src, timeout=15)
            dst_c = sqlite3.connect(snap, timeout=15)
            try:
                src_c.backup(dst_c)
            finally:
                dst_c.close()
                src_c.close()
        else:
            snap = ""

        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
            if snap and os.path.isfile(snap):
                zf.write(snap, arcname="ledger.db")
                included.append("ledger.db")
            for rel, arc in MIGRATION_FILES:
                if arc == "ledger.db":
                    continue
                p = os.path.join(ddir, rel)
                if not os.path.isfile(p) and rel == "warehouse_rules.json":
                    p = os.path.join(runtime_env.BASE_DIR, "warehouse_rules.json")
                if os.path.isfile(p):
                    zf.write(p, arcname=arc)
                    included.append(arc)
            meta = {
                "exportedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "files": included,
                "note": "仅含发送账本、司机固定车号与仓库简称规则，不含任何密码、Cookie、Token 或企业微信密钥",
            }
            zf.writestr("manifest.json", json.dumps(meta, ensure_ascii=False, indent=2))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"ok": True, "path": out_path, "files": included, "size": os.path.getsize(out_path),
            "message": "已生成跨机迁移包：%s（含 %d 个数据文件，不含密钥凭据）" % (os.path.basename(out_path), len(included))}


def _extract_incoming_from_dir(src_dir):
    """从目录（支持同事的 .cache 目录、项目根目录或解压后的迁移包目录）提取安得/恒安/敏思达/司机固定车号与自定义规则。"""
    annto_v = {}
    hengan_r = {}
    konka_r = {}
    driver_fix = {}
    custom_rules = []

    def find_first(*rels):
        for r in rels:
            p = os.path.join(src_dir, r)
            if os.path.isfile(p):
                return p
        return None

    # 1) 优先从 SQLite ledger.db 读取（如果迁移源里有）
    db_p = find_first("ledger.db", os.path.join(".cache", "ledger.db"))
    if db_p:
        conn = sqlite3.connect(db_p, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            for row in conn.execute("SELECT namespace, k, value_json FROM history_kv"):
                val = json.loads(row["value_json"])
                if row["namespace"] == "annto":
                    annto_v[row["k"]] = val
                elif row["namespace"] == "hengan":
                    hengan_r[row["k"]] = val
                elif row["namespace"] == "konka":
                    konka_r[row["k"]] = val
            try:
                for row in conn.execute("SELECT name, city, scope, all_kw, any_kw, recv_kw, enabled, note FROM custom_warehouse_rules"):
                    custom_rules.append(dict(row))
            except Exception:
                pass
        finally:
            conn.close()

    # 2) 再合并 JSON 历史（覆盖同事旧版只有 sent_history.json / hengan/history.json 的情况）
    an_json = find_first("sent_history.json", os.path.join(".cache", "sent_history.json"))
    if an_json:
        d = _read_json_file(an_json) or {}
        annto_v, _, _ = _merge_dict_records(annto_v, d.get("vehicles") or {})

    hg_json = find_first(os.path.join("hengan", "history.json"), os.path.join(".cache", "hengan", "history.json"), "history.json")
    if hg_json:
        d = _read_json_file(hg_json) or {}
        if isinstance(d.get("rows"), dict):
            hengan_r, _, _ = _merge_dict_records(hengan_r, d.get("rows") or {})

    kk_json = find_first(os.path.join("konka", "sent_history.json"), os.path.join(".cache", "konka", "sent_history.json"))
    if kk_json:
        d = _read_json_file(kk_json) or {}
        if isinstance(d.get("rows"), dict):
            konka_r, _, _ = _merge_dict_records(konka_r, d.get("rows") or {})

    df_json = find_first("driver_plate_fix.json", os.path.join(".cache", "driver_plate_fix.json"))
    if df_json:
        d = _read_json_file(df_json) or {}
        if isinstance(d.get("units"), dict):
            driver_fix = dict(d.get("units") or {})

    return annto_v, hengan_r, konka_r, driver_fix, custom_rules


def import_history_source(source_path, data_dir=None, ledger=None, dry_run=False):
    """从同事旧 .cache 目录、单个 sent_history.json 或迁移 .zip 包无损合并导入发送历史。"""
    src = os.path.abspath(str(source_path or "").strip())
    if not os.path.exists(src):
        raise FileNotFoundError("找不到要导入的路径：%s" % src)
    ddir = os.path.abspath(data_dir or runtime_env.DATA_DIR)
    cdir = os.path.join(ddir, ".cache")
    os.makedirs(cdir, exist_ok=True)

    tmp = None
    try:
        if os.path.isfile(src) and src.lower().endswith(".zip"):
            tmp = tempfile.mkdtemp(prefix="ledger-import-")
            with zipfile.ZipFile(src, "r") as zf:
                # 防止 zip 路径穿越
                for member in zf.namelist():
                    target = os.path.abspath(os.path.join(tmp, member))
                    if not target.startswith(os.path.abspath(tmp) + os.sep) and target != os.path.abspath(tmp):
                        raise ValueError("迁移包包含非法路径：%s" % member)
                zf.extractall(tmp)
            annto_in, hengan_in, konka_in, df_in, cr_in = _extract_incoming_from_dir(tmp)
        elif os.path.isfile(src) and src.lower().endswith(".json"):
            d = _read_json_file(src) or {}
            annto_in = d.get("vehicles") if isinstance(d.get("vehicles"), dict) else {}
            is_kk = "konka" in os.path.normcase(src)
            hengan_in = d.get("rows") if (isinstance(d.get("rows"), dict) and not is_kk) else {}
            konka_in = d.get("rows") if (isinstance(d.get("rows"), dict) and is_kk) else {}
            df_in = d.get("units") if isinstance(d.get("units"), dict) else {}
            cr_in = []
        elif os.path.isdir(src):
            annto_in, hengan_in, konka_in, df_in, cr_in = _extract_incoming_from_dir(src)
        else:
            raise ValueError("不支持的导入格式：请选择 .cache 目录、sent_history.json 或迁移 .zip 包")

        db = ledger or LedgerDB(cdir)
        an_hist_path = os.path.join(cdir, "sent_history.json")
        hg_hist_path = os.path.join(cdir, "hengan", "history.json")
        kk_hist_path = os.path.join(cdir, "konka", "sent_history.json")
        df_path = os.path.join(cdir, "driver_plate_fix.json")

        cur_annto = db.load_namespace("annto", mirror_json_path=an_hist_path, mirror_root_key="vehicles")
        cur_hengan = db.load_namespace("hengan", mirror_json_path=hg_hist_path, mirror_root_key="rows")
        cur_konka = db.load_namespace("konka", mirror_json_path=kk_hist_path, mirror_root_key="rows")
        cur_df = (_read_json_file(df_path) or {}).get("units") or {}

        merged_an, an_add, an_upd = _merge_dict_records(cur_annto, annto_in)
        merged_hg, hg_add, hg_upd = _merge_dict_records(cur_hengan, hengan_in)
        merged_kk, kk_add, kk_upd = _merge_dict_records(cur_konka, konka_in)
        merged_df, df_add, df_upd = _merge_dict_records(cur_df, df_in)

        summary = {
            "ok": True,
            "dryRun": bool(dry_run),
            "source": src,
            "annto": {"incoming": len(annto_in), "added": an_add, "updated": an_upd, "totalAfter": len(merged_an)},
            "hengan": {"incoming": len(hengan_in), "added": hg_add, "updated": hg_upd, "totalAfter": len(merged_hg)},
            "konka": {"incoming": len(konka_in), "added": kk_add, "updated": kk_upd, "totalAfter": len(merged_kk)},
            "driverFix": {"incoming": len(df_in), "added": df_add, "updated": df_upd, "totalAfter": len(merged_df)},
            "customRules": {"incoming": len(cr_in)},
        }
        if dry_run:
            summary["message"] = "预检完成：将新增安得 %d 条、恒安 %d 条、敏思达 %d 条、司机固定车号 %d 条记录" % (an_add, hg_add, kk_add, df_add)
            return summary

        # 导入前先做一次安全备份
        db.create_backup()
        if annto_in:
            db.save_namespace("annto", merged_an, mirror_json_path=an_hist_path, mirror_root_key="vehicles", backup=False)
        if hengan_in:
            db.save_namespace("hengan", merged_hg, mirror_json_path=hg_hist_path, mirror_root_key="rows", backup=False)
        if konka_in:
            db.save_namespace("konka", merged_kk, mirror_json_path=kk_hist_path, mirror_root_key="rows", backup=False)
        if df_in:
            os.makedirs(os.path.dirname(df_path), exist_ok=True)
            tmp_df = df_path + ".tmp"
            with open(tmp_df, "w", encoding="utf-8") as f:
                json.dump({"units": merged_df, "importedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
                          f, ensure_ascii=False, indent=1)
            os.replace(tmp_df, df_path)
        existing_rules = {(r["name"], r["city"], r["any_kw"]) for r in db.list_custom_rules(include_disabled=True)}
        cr_added = 0
        for cr in cr_in:
            sig = (cr.get("name") or "", cr.get("city") or "", cr.get("any_kw") or "")
            if sig[0] and sig not in existing_rules:
                db.save_custom_rule(cr)
                existing_rules.add(sig)
                cr_added += 1
        summary["customRules"]["added"] = cr_added
        summary["message"] = (
            "历史迁移完成：安得新增 %d 条（共 %d 条）、恒安新增 %d 条（共 %d 条）、司机固定车号新增 %d 条"
            % (an_add, len(merged_an), hg_add, len(merged_hg), df_add)
        )
        return summary
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="发运操作台跨电脑账本迁移工具")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_exp = sub.add_parser("export", help="打包当前发送账本与仓库规则迁移 zip（不含密码/Cookie/密钥）")
    p_exp.add_argument("out", nargs="?", default="", help="输出 zip 路径（默认导出到数据目录/导出/）")
    p_imp = sub.add_parser("import", help="导入同事旧 .cache 目录、sent_history.json 或迁移 zip")
    p_imp.add_argument("source", help="要导入的目录或文件路径")
    p_imp.add_argument("--dry-run", action="store_true", help="仅预检不写入")
    args = parser.parse_args(argv)
    if args.cmd == "export":
        res = export_migration_bundle(out_path=args.out or None)
    else:
        res = import_history_source(args.source, dry_run=args.dry_run)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
