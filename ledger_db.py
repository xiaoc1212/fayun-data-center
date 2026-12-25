# -*- coding: utf-8 -*-
"""SQLite 单文件安全账本：去重历史、自动备份、损坏停发自锁、发送超时「结果不明」追踪、导出记录与自定义仓库简称表。

设计目标：
1. 防止历史文件截断或损坏时静默回退为空字典导致全量重发：一旦主账本或镜像 JSON 损坏，立刻进入
   corrupt 锁定态，拒绝一切手动/定时/口令发送，并支持从最近的自动备份一键恢复；
2. 记录每次真实发送的生命周期（sending -> sent / failed / uncertain），网络超时标记为「结果不明」，
   由人工对照企微群确认后再决定标已发或重发；
3. 兼容原有 JSON 镜像读写（供历史检查与对照测试读取），并在首次运行时自动导入已有 JSON 历史。
"""
import datetime
import json
import os
import shutil
import sqlite3
import threading


def _now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class LedgerCorruptError(RuntimeError):
    """账本文件损坏或不可读，为防止重复发群已强制停止发送。"""


class LedgerDB:
    def __init__(self, cache_dir):
        self._lock = threading.RLock()
        self.cache_dir = cache_dir
        self.db_path = os.path.join(cache_dir, "ledger.db")
        self.backup_dir = os.path.join(cache_dir, "backups")
        self.latest_backup = os.path.join(cache_dir, "ledger.db.bak")
        self._corrupt = False
        self._corrupt_reason = ""
        self._corrupt_source = ""
        self._last_backup_at = ""
        self._init_db()

    def _connect(self, path=None):
        p = path or self.db_path
        conn = sqlite3.connect(p, timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _set_corrupt(self, source, reason):
        self._corrupt = True
        self._corrupt_source = str(source or "")
        self._corrupt_reason = str(reason or "账本文件损坏")

    def _clear_corrupt(self):
        self._corrupt = False
        self._corrupt_source = ""
        self._corrupt_reason = ""

    def _init_db(self):
        with self._lock:
            os.makedirs(self.cache_dir, exist_ok=True)
            os.makedirs(self.backup_dir, exist_ok=True)
            try:
                conn = self._connect()
                try:
                    chk = conn.execute("PRAGMA quick_check").fetchone()
                    if not chk or str(chk[0]).lower() != "ok":
                        raise sqlite3.DatabaseError("PRAGMA quick_check failed: %r" % (chk,))
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.execute("PRAGMA synchronous=FULL")
                    conn.executescript("""
                        CREATE TABLE IF NOT EXISTS history_kv (
                            namespace TEXT NOT NULL,
                            k TEXT NOT NULL,
                            value_json TEXT NOT NULL,
                            updated_at TEXT NOT NULL,
                            PRIMARY KEY (namespace, k)
                        );
                        CREATE TABLE IF NOT EXISTS send_attempts (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            platform TEXT NOT NULL,
                            unit_key TEXT NOT NULL,
                            plate TEXT NOT NULL DEFAULT '',
                            group_name TEXT NOT NULL DEFAULT '',
                            chat_id TEXT NOT NULL DEFAULT '',
                            status TEXT NOT NULL,
                            message_preview TEXT NOT NULL DEFAULT '',
                            error TEXT NOT NULL DEFAULT '',
                            created_at TEXT NOT NULL,
                            updated_at TEXT NOT NULL
                        );
                        CREATE INDEX IF NOT EXISTS idx_attempts_key_status
                            ON send_attempts(platform, unit_key, status);
                        CREATE TABLE IF NOT EXISTS excel_exports (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            platform TEXT NOT NULL,
                            file_path TEXT NOT NULL,
                            txt_path TEXT NOT NULL DEFAULT '',
                            row_count INTEGER NOT NULL DEFAULT 0,
                            summary TEXT NOT NULL DEFAULT '',
                            created_at TEXT NOT NULL
                        );
                        CREATE TABLE IF NOT EXISTS custom_warehouse_rules (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            name TEXT NOT NULL,
                            city TEXT NOT NULL DEFAULT '',
                            scope TEXT NOT NULL DEFAULT 'all',
                            all_kw TEXT NOT NULL DEFAULT '',
                            any_kw TEXT NOT NULL DEFAULT '',
                            recv_kw TEXT NOT NULL DEFAULT '',
                            enabled INTEGER NOT NULL DEFAULT 1,
                            note TEXT NOT NULL DEFAULT '',
                            updated_at TEXT NOT NULL
                        );
                        CREATE TABLE IF NOT EXISTS account_remarks (
                            platform TEXT NOT NULL,
                            account_key TEXT NOT NULL,
                            remark TEXT NOT NULL,
                            updated_at TEXT NOT NULL,
                            PRIMARY KEY (platform, account_key)
                        );
                    """)
                    conn.commit()
                finally:
                    conn.close()
            except Exception as exc:
                self._set_corrupt("ledger.db", "SQLite 账本无法读取或已损坏：%s" % exc)

    def verify_health(self, mirror_json_paths=None):
        """校验 SQLite 主库及镜像 JSON 文件是否完整；任一损坏即进入自锁状态。"""
        with self._lock:
            # 1) 检查 SQLite 主库
            if os.path.exists(self.db_path):
                try:
                    conn = self._connect()
                    try:
                        chk = conn.execute("PRAGMA quick_check").fetchone()
                        if not chk or str(chk[0]).lower() != "ok":
                            raise sqlite3.DatabaseError("quick_check=%r" % (chk,))
                        conn.execute("SELECT COUNT(*) FROM history_kv").fetchone()
                    finally:
                        conn.close()
                except Exception as exc:
                    self._set_corrupt("ledger.db", "SQLite 账本损坏：%s" % exc)
                    return False
            # 2) 检查外部镜像 JSON 文件（防止旧历史文件被截断一半后程序静默当成全部未发）
            for label, path, root_key in (mirror_json_paths or []):
                if not path or not os.path.exists(path):
                    continue
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if not isinstance(data, dict) or not isinstance(data.get(root_key), dict):
                        raise ValueError("缺少有效字典字段 %s" % root_key)
                except Exception as exc:
                    self._set_corrupt(label, "历史文件 %s 已损坏或被截断：%s" % (os.path.basename(path), exc))
                    return False
            self._clear_corrupt()
            return True

    def is_corrupt(self):
        with self._lock:
            return bool(self._corrupt)

    def ensure_writable(self, mirror_json_paths=None):
        with self._lock:
            if not self.verify_health(mirror_json_paths):
                raise LedgerCorruptError(self._corrupt_reason or "发送记录账本损坏，已停止发送")

    def list_backups(self):
        with self._lock:
            out = []
            if os.path.isfile(self.latest_backup):
                st = os.stat(self.latest_backup)
                out.append({
                    "name": os.path.basename(self.latest_backup),
                    "path": self.latest_backup,
                    "size": st.st_size,
                    "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    "latest": True,
                })
            if os.path.isdir(self.backup_dir):
                names = sorted(os.listdir(self.backup_dir), reverse=True)
                for n in names:
                    if not n.endswith(".db"):
                        continue
                    p = os.path.join(self.backup_dir, n)
                    if not os.path.isfile(p):
                        continue
                    st = os.stat(p)
                    out.append({
                        "name": n, "path": p, "size": st.st_size,
                        "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                        "latest": False,
                    })
            return out

    def status(self, mirror_json_paths=None):
        with self._lock:
            self.verify_health(mirror_json_paths)
            counts = {"annto": 0, "hengan": 0, "uncertain": 0, "exports": 0, "customRules": 0}
            if not self._corrupt:
                try:
                    conn = self._connect()
                    try:
                        for row in conn.execute("SELECT namespace, COUNT(*) AS c FROM history_kv GROUP BY namespace"):
                            if row["namespace"] in counts:
                                counts[row["namespace"]] = int(row["c"])
                        counts["uncertain"] = int(conn.execute(
                            "SELECT COUNT(*) FROM send_attempts WHERE status='uncertain'"
                        ).fetchone()[0])
                        counts["exports"] = int(conn.execute("SELECT COUNT(*) FROM excel_exports").fetchone()[0])
                        counts["customRules"] = int(conn.execute(
                            "SELECT COUNT(*) FROM custom_warehouse_rules WHERE enabled=1"
                        ).fetchone()[0])
                    finally:
                        conn.close()
                except Exception as exc:
                    self._set_corrupt("ledger.db", "读取账本统计失败：%s" % exc)
            return {
                "ok": not self._corrupt,
                "corrupt": bool(self._corrupt),
                "source": self._corrupt_source,
                "reason": self._corrupt_reason,
                "dbPath": self.db_path,
                "lastBackupAt": self._last_backup_at,
                "backups": self.list_backups(),
                "counts": counts,
            }

    def create_backup(self):
        """使用 SQLite 在线备份 API 生成一致性备份（保留最新 .bak 及最近 8 份快照）。"""
        with self._lock:
            if self._corrupt or not os.path.isfile(self.db_path):
                return ""
            os.makedirs(self.backup_dir, exist_ok=True)
            tmp = self.latest_backup + ".tmp"
            src = self._connect(self.db_path)
            dst = self._connect(tmp)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            os.replace(tmp, self.latest_backup)
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            snap = os.path.join(self.backup_dir, "ledger_%s.db" % stamp)
            if not os.path.exists(snap):
                shutil.copy2(self.latest_backup, snap)
            # 仅保留最近 8 份历史快照
            snaps = sorted(n for n in os.listdir(self.backup_dir) if n.startswith("ledger_") and n.endswith(".db"))
            for old in snaps[:-8]:
                try:
                    os.remove(os.path.join(self.backup_dir, old))
                except Exception:
                    pass
            self._last_backup_at = _now_str()
            return self.latest_backup

    def load_namespace(self, namespace, mirror_json_path=None, mirror_root_key="vehicles"):
        """读取指定命名空间全部历史键值；若主库为空而镜像 JSON 完好则自动迁移入库。"""
        with self._lock:
            self.ensure_writable([(namespace, mirror_json_path, mirror_root_key)] if mirror_json_path else None)
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT k, value_json FROM history_kv WHERE namespace=?", (namespace,)
                ).fetchall()
            finally:
                conn.close()
            out = {}
            for r in rows:
                try:
                    out[r["k"]] = json.loads(r["value_json"])
                except Exception:
                    continue
            if not out and mirror_json_path and os.path.isfile(mirror_json_path):
                with open(mirror_json_path, "r", encoding="utf-8") as f:
                    data = json.load(f) or {}
                src = data.get(mirror_root_key) or {}
                if src:
                    self.save_namespace(namespace, src, mirror_json_path=None, backup=True)
                    return dict(src)
            return out

    def save_namespace(self, namespace, mapping, mirror_json_path=None, mirror_root_key="vehicles",
                       extra_json=None, backup=True):
        """以事务方式全量写入指定命名空间，可选同步原子写入镜像 JSON 并滚动备份。"""
        with self._lock:
            if self._corrupt:
                raise LedgerCorruptError(self._corrupt_reason or "账本损坏，禁止写入")
            if backup and os.path.isfile(self.db_path):
                try:
                    self.create_backup()
                except Exception:
                    pass
            now = _now_str()
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM history_kv WHERE namespace=?", (namespace,))
                items = [
                    (namespace, str(k), json.dumps(v, ensure_ascii=False), now)
                    for k, v in (mapping or {}).items()
                ]
                if items:
                    conn.executemany(
                        "INSERT INTO history_kv(namespace, k, value_json, updated_at) VALUES (?, ?, ?, ?)",
                        items,
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            if mirror_json_path:
                os.makedirs(os.path.dirname(mirror_json_path), exist_ok=True)
                payload = dict(extra_json or {})
                payload[mirror_root_key] = dict(mapping or {})
                tmp = mirror_json_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=1)
                os.replace(tmp, mirror_json_path)

    def restore_from_backup(self, backup_name=None, mirrors=None):
        """从最近一份校验通过的备份恢复 SQLite 主库，并同步重建镜像 JSON。"""
        with self._lock:
            cands = self.list_backups()
            chosen = None
            if backup_name:
                for b in cands:
                    if b["name"] == backup_name:
                        chosen = b["path"]
                        break
            elif cands:
                chosen = cands[0]["path"]
            if not chosen or not os.path.isfile(chosen):
                raise RuntimeError("没有找到可用的账本备份文件")
            # 先校验备份完整性
            conn = self._connect(chosen)
            try:
                chk = conn.execute("PRAGMA quick_check").fetchone()
                if not chk or str(chk[0]).lower() != "ok":
                    raise RuntimeError("备份文件本身已损坏，无法恢复")
            finally:
                conn.close()
            # 将损坏的旧文件挪走留证
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            for suffix in ("", "-wal", "-shm"):
                p = self.db_path + suffix
                if os.path.isfile(p):
                    try:
                        os.replace(p, "%s.corrupt_%s" % (p, stamp))
                    except Exception:
                        pass
            shutil.copy2(chosen, self.db_path)
            self._clear_corrupt()
            self._init_db()
            # 用恢复后的 SQLite 重建全部镜像 JSON（修复被截断的 sent_history.json 等）
            restored_counts = {}
            for ns, mpath, rkey in (mirrors or []):
                data = self.load_namespace(ns, mirror_json_path=None)
                restored_counts[ns] = len(data)
                if mpath:
                    os.makedirs(os.path.dirname(mpath), exist_ok=True)
                    if os.path.isfile(mpath):
                        try:
                            os.replace(mpath, "%s.corrupt_%s" % (mpath, stamp))
                        except Exception:
                            pass
                    tmp = mpath + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump({rkey: data, "restoredAt": _now_str()}, f, ensure_ascii=False, indent=1)
                    os.replace(tmp, mpath)
            return {"ok": True, "backup": os.path.basename(chosen), "counts": restored_counts,
                    "message": "已从备份 %s 恢复账本，请先对照企微群核对已发送车辆后再发新车" % os.path.basename(chosen)}

    # ---------------- 发送尝试与「结果不明」保护 ----------------
    def record_send_attempt(self, platform, unit_key, status, plate="", group_name="",
                            chat_id="", message_preview="", error=""):
        with self._lock:
            if self._corrupt:
                return 0
            now = _now_str()
            conn = self._connect()
            try:
                cur = conn.execute(
                    """INSERT INTO send_attempts
                       (platform, unit_key, plate, group_name, chat_id, status, message_preview, error, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (platform, str(unit_key), str(plate or ""), str(group_name or ""),
                     str(chat_id or ""), str(status), str(message_preview or "")[:500],
                     str(error or "")[:500], now, now),
                )
                conn.commit()
                return int(cur.lastrowid or 0)
            finally:
                conn.close()

    def update_send_attempt(self, attempt_id, status, error=""):
        if not attempt_id:
            return
        with self._lock:
            if self._corrupt:
                return
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE send_attempts SET status=?, error=?, updated_at=? WHERE id=?",
                    (str(status), str(error or "")[:500], _now_str(), int(attempt_id)),
                )
                conn.commit()
            finally:
                conn.close()

    def list_uncertain_attempts(self, platform=None):
        with self._lock:
            if self._corrupt:
                return []
            conn = self._connect()
            try:
                if platform:
                    rows = conn.execute(
                        "SELECT * FROM send_attempts WHERE status='uncertain' AND platform=? ORDER BY id DESC",
                        (platform,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM send_attempts WHERE status='uncertain' ORDER BY id DESC"
                    ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def resolve_uncertain(self, attempt_id=None, unit_key=None, resolution="resolved"):
        with self._lock:
            if self._corrupt:
                return 0
            conn = self._connect()
            try:
                if attempt_id:
                    cur = conn.execute(
                        "UPDATE send_attempts SET status=?, updated_at=? WHERE id=? AND status='uncertain'",
                        (resolution, _now_str(), int(attempt_id)),
                    )
                elif unit_key:
                    cur = conn.execute(
                        "UPDATE send_attempts SET status=?, updated_at=? WHERE unit_key=? AND status='uncertain'",
                        (resolution, _now_str(), str(unit_key)),
                    )
                else:
                    return 0
                conn.commit()
                return int(cur.rowcount or 0)
            finally:
                conn.close()

    def list_recent_attempts(self, limit=60):
        with self._lock:
            if self._corrupt:
                return []
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM send_attempts ORDER BY id DESC LIMIT ?", (int(limit),)
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    # ---------------- Excel 导出台账 ----------------
    def record_export(self, platform, file_path, txt_path="", row_count=0, summary=""):
        with self._lock:
            if self._corrupt or not file_path:
                return 0
            conn = self._connect()
            try:
                cur = conn.execute(
                    """INSERT INTO excel_exports(platform, file_path, txt_path, row_count, summary, created_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (platform, str(file_path), str(txt_path or ""), int(row_count or 0),
                     str(summary or ""), _now_str()),
                )
                conn.commit()
                return int(cur.lastrowid or 0)
            finally:
                conn.close()

    def list_exports(self, limit=50):
        with self._lock:
            if self._corrupt:
                return []
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM excel_exports ORDER BY id DESC LIMIT ?", (int(limit),)
                ).fetchall()
                out = []
                for r in rows:
                    d = dict(r)
                    d["exists"] = os.path.isfile(d["file_path"])
                    d["txtExists"] = bool(d["txt_path"]) and os.path.isfile(d["txt_path"])
                    d["fileName"] = os.path.basename(d["file_path"])
                    d["dirPath"] = os.path.dirname(d["file_path"])
                    out.append(d)
                return out
            finally:
                conn.close()

    # ---------------- 自定义可编辑仓库简称规则表 ----------------
    def list_custom_rules(self, include_disabled=True):
        with self._lock:
            if self._corrupt:
                return []
            conn = self._connect()
            try:
                sql = "SELECT * FROM custom_warehouse_rules ORDER BY id ASC" if include_disabled else \
                      "SELECT * FROM custom_warehouse_rules WHERE enabled=1 ORDER BY id ASC"
                return [dict(r) for r in conn.execute(sql).fetchall()]
            finally:
                conn.close()

    def save_custom_rule(self, rule):
        with self._lock:
            if self._corrupt:
                raise LedgerCorruptError(self._corrupt_reason)
            rid = rule.get("id")
            name = str(rule.get("name") or "").strip()
            if not name:
                raise ValueError("简称名称不能为空")
            city = str(rule.get("city") or "").strip()
            scope = str(rule.get("scope") or "all").strip() or "all"
            all_kw = str(rule.get("all_kw") or "").strip()
            any_kw = str(rule.get("any_kw") or "").strip()
            recv_kw = str(rule.get("recv_kw") or "").strip()
            enabled = 1 if rule.get("enabled", True) else 0
            note = str(rule.get("note") or "").strip()
            now = _now_str()
            conn = self._connect()
            try:
                if rid:
                    conn.execute(
                        """UPDATE custom_warehouse_rules
                           SET name=?, city=?, scope=?, all_kw=?, any_kw=?, recv_kw=?, enabled=?, note=?, updated_at=?
                           WHERE id=?""",
                        (name, city, scope, all_kw, any_kw, recv_kw, enabled, note, now, int(rid)),
                    )
                else:
                    cur = conn.execute(
                        """INSERT INTO custom_warehouse_rules
                           (name, city, scope, all_kw, any_kw, recv_kw, enabled, note, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (name, city, scope, all_kw, any_kw, recv_kw, enabled, note, now),
                    )
                    rid = cur.lastrowid
                conn.commit()
                return int(rid)
            finally:
                conn.close()

    def delete_custom_rule(self, rid):
        with self._lock:
            if self._corrupt:
                raise LedgerCorruptError(self._corrupt_reason)
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM custom_warehouse_rules WHERE id=?", (int(rid),))
                conn.commit()
                return int(cur.rowcount or 0)
            finally:
                conn.close()

    # ---------------- 账号自定义备注名 ----------------
    def get_account_remarks(self):
        with self._lock:
            if self._corrupt:
                return {}
            conn = self._connect()
            try:
                rows = conn.execute("SELECT platform, account_key, remark FROM account_remarks").fetchall()
                return {(str(r[0]), str(r[1])): str(r[2]) for r in rows if str(r[2] or "").strip()}
            except Exception:
                return {}
            finally:
                conn.close()

    def set_account_remark(self, platform, account_key, remark):
        plat = str(platform or "").strip()
        key = str(account_key or "").strip()
        val = str(remark or "").strip()[:32]
        if not plat or not key:
            raise ValueError("缺少平台或账号标识")
        with self._lock:
            if self._corrupt:
                raise LedgerCorruptError(self._corrupt_reason)
            conn = self._connect()
            try:
                if not val:
                    conn.execute("DELETE FROM account_remarks WHERE platform=? AND account_key=?", (plat, key))
                else:
                    conn.execute(
                        """INSERT INTO account_remarks(platform, account_key, remark, updated_at)
                           VALUES (?, ?, ?, ?)
                           ON CONFLICT(platform, account_key) DO UPDATE SET
                             remark=excluded.remark, updated_at=excluded.updated_at""",
                        (plat, key, val, _now_str()),
                    )
                conn.commit()
                return val
            finally:
                conn.close()
