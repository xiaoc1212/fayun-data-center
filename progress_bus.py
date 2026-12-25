# -*- coding: utf-8 -*-
"""轻量级实时任务进度总线（支持按需 SSE 流式推送、F5 刷新快照恢复与随时安全中止）。

设计原则：
- 纯 Python 标准库实现（threading.Condition），零外部依赖；
- 平时无常驻连接，只在任务执行期间建立按需 SSE 流，任务结束自动关闭；
- 中止信号通过可中断 sleep（0.15s 粒度）与循环前检查及时生效，且不破坏已落盘缓存。
"""
import datetime
import json
import threading
import time
import uuid


class JobCancelledError(Exception):
    """用户主动点击中止后抛出的可控异常。"""


def _hms():
    return datetime.datetime.now().strftime("%H:%M:%S")


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class ProgressBus(object):
    MAX_LOGS = 150
    MAX_JOBS = 24

    def __init__(self):
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._jobs = {}          # jobId -> dict
        self._order = []         # insertion order for pruning
        self._seq = 0

    def _public_job(self, j):
        now_t = time.time()
        end_t = j.get("_endTs") or now_t
        elapsed = max(0.0, round(end_t - float(j.get("_startTs") or now_t), 1))
        return {
            "jobId": j["jobId"],
            "scope": j["scope"],
            "title": j["title"],
            "status": j["status"],       # running | done | failed | cancelled
            "pct": int(j.get("pct") or 0),
            "step": j.get("step") or "",
            "logs": list(j.get("logs") or []),
            "startedAt": j.get("startedAt") or "",
            "updatedAt": j.get("updatedAt") or "",
            "elapsedSec": elapsed,
            "cancellable": bool(j.get("cancellable", True)) and j["status"] == "running",
            "cancelled": bool(j.get("cancelled")),
            "extra": dict(j.get("extra") or {}),
        }

    def start(self, scope, title="", job_id=None, cancellable=True):
        jid = str(job_id or "").strip() or ("%s-%s" % (scope, uuid.uuid4().hex[:8]))
        now_ts = time.time()
        now_s = _now()
        with self._cond:
            self._seq += 1
            j = {
                "jobId": jid,
                "scope": str(scope or "task"),
                "title": str(title or scope or "任务"),
                "status": "running",
                "pct": 3,
                "step": str(title or "准备开始…"),
                "logs": [{"ts": _hms(), "msg": str(title or "任务已启动")}],
                "startedAt": now_s,
                "updatedAt": now_s,
                "_startTs": now_ts,
                "_endTs": 0.0,
                "cancellable": bool(cancellable),
                "cancelled": False,
                "extra": {},
                "_seq": self._seq,
            }
            self._jobs[jid] = j
            if jid in self._order:
                self._order.remove(jid)
            self._order.append(jid)
            while len(self._order) > self.MAX_JOBS:
                old = self._order.pop(0)
                if old != jid and (self._jobs.get(old) or {}).get("status") != "running":
                    self._jobs.pop(old, None)
            self._cond.notify_all()
        return jid

    def emit(self, job_id, message, pct=None, step=None, extra=None):
        if not job_id:
            return
        with self._cond:
            j = self._jobs.get(job_id)
            if not j:
                return
            self._seq += 1
            msg = str(message or "").strip()
            if msg:
                j["logs"].append({"ts": _hms(), "msg": msg})
                if len(j["logs"]) > self.MAX_LOGS:
                    j["logs"] = j["logs"][-self.MAX_LOGS:]
            if pct is not None:
                try:
                    j["pct"] = max(0, min(100, int(pct)))
                except Exception:
                    pass
            if step is not None:
                j["step"] = str(step)
            elif msg:
                j["step"] = msg
            if isinstance(extra, dict) and extra:
                j["extra"].update(extra)
            j["updatedAt"] = _now()
            j["_seq"] = self._seq
            self._cond.notify_all()

    def finish(self, job_id, ok=True, message="", cancelled=False, extra=None):
        if not job_id:
            return
        with self._cond:
            j = self._jobs.get(job_id)
            if not j:
                return
            self._seq += 1
            is_cancel = bool(cancelled or j.get("cancelled"))
            j["status"] = "cancelled" if is_cancel else ("done" if ok else "failed")
            if ok and not is_cancel:
                j["pct"] = 100
            msg = str(message or "").strip()
            if not msg:
                msg = "已中止" if is_cancel else ("完成" if ok else "执行失败")
            j["step"] = msg
            j["logs"].append({"ts": _hms(), "msg": msg})
            if len(j["logs"]) > self.MAX_LOGS:
                j["logs"] = j["logs"][-self.MAX_LOGS:]
            if isinstance(extra, dict) and extra:
                j["extra"].update(extra)
            j["updatedAt"] = _now()
            j["_endTs"] = time.time()
            j["_seq"] = self._seq
            self._cond.notify_all()

    def cancel(self, job_id=None, scope=None):
        hit = []
        with self._cond:
            targets = []
            if job_id and job_id in self._jobs:
                targets = [self._jobs[job_id]]
            else:
                for j in self._jobs.values():
                    if j["status"] != "running":
                        continue
                    if scope and j["scope"] != scope:
                        continue
                    targets.append(j)
            for j in targets:
                if j["status"] != "running":
                    continue
                self._seq += 1
                j["cancelled"] = True
                j["step"] = "正在中止当前操作…"
                j["logs"].append({"ts": _hms(), "msg": "收到中止指令，正在安全停止当前步骤…"})
                j["updatedAt"] = _now()
                j["_seq"] = self._seq
                hit.append(j["jobId"])
            if hit:
                self._cond.notify_all()
        return hit

    def is_cancelled(self, job_id):
        if not job_id:
            return False
        with self._lock:
            j = self._jobs.get(job_id)
            return bool(j and j.get("cancelled"))

    def check_cancelled(self, job_id):
        if self.is_cancelled(job_id):
            raise JobCancelledError("已按你的要求中止查询（已缓存的数据已保留）")

    def sleep(self, job_id, seconds):
        """可被中止信号随时唤醒的等待（最长响应延迟 0.15 秒）。"""
        end = time.time() + max(0.0, float(seconds or 0))
        while True:
            self.check_cancelled(job_id)
            rem = end - time.time()
            if rem <= 0:
                return
            time.sleep(min(0.15, rem))

    def snapshot(self, job_id=None, scope=None):
        with self._lock:
            if job_id:
                j = self._jobs.get(job_id)
                jobs = [self._public_job(j)] if j else []
            else:
                jobs = [self._public_job(self._jobs[k]) for k in reversed(self._order)
                        if k in self._jobs and (not scope or self._jobs[k]["scope"] == scope)]
            active = [x for x in jobs if x["status"] == "running"]
            return {"ok": True, "jobs": jobs[:12], "active": active}

    def iter_sse(self, job_id=None, scope=None, wait_register=6.0, max_duration=600.0):
        """按需 SSE 事件生成器：订阅指定 jobId（或所有运行中任务），任务全部结束后自动关闭连接。"""
        start_t = time.time()
        last_seq = -1
        saw_job = False
        while time.time() - start_t < max_duration:
            with self._cond:
                matched = []
                if job_id:
                    j = self._jobs.get(job_id)
                    if j:
                        matched = [j]
                else:
                    matched = [self._jobs[k] for k in self._order if k in self._jobs
                               and (not scope or self._jobs[k]["scope"] == scope)
                               and (self._jobs[k]["status"] == "running" or time.time() - (self._jobs[k].get("_endTs") or 0) < 3.0)]
                if matched:
                    saw_job = True
                cur_seq = max([m.get("_seq", 0) for m in matched] or [0])
                running = any(m["status"] == "running" for m in matched)
                if matched and cur_seq != last_seq:
                    payload = {"jobs": [self._public_job(m) for m in matched], "done": not running}
                    last_seq = cur_seq
                else:
                    payload = None
                    if saw_job and not running:
                        break
                    if not saw_job and (time.time() - start_t >= wait_register):
                        yield "event: done\ndata: %s\n\n" % json.dumps({"jobs": [], "done": True}, ensure_ascii=False)
                        return
                    self._cond.wait(timeout=1.0)
            if payload is not None:
                yield "event: progress\ndata: %s\n\n" % json.dumps(payload, ensure_ascii=False)
                if payload["done"]:
                    return
            else:
                yield ": keepalive\n\n"


PROGRESS = ProgressBus()
