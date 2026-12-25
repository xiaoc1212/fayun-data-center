# -*- coding: utf-8 -*-
"""企业微信联动：
1) 智能机器人长连接（WebSocket）：接收群聊/单聊 @机器人 口令，回复消息、主动推送、上传并发送文件
2) 群机器人 Webhook（备用推送通道）：markdown 消息 + 文件

协议参考：企业微信智能机器人长连接 wss://openws.work.weixin.qq.com
"""
import asyncio
import base64
import hashlib
import json
import os
import ssl
import sys
import threading
import time
import urllib.parse
import uuid

import runtime_env

runtime_env.add_libs_path()

try:
    import requests
except Exception:
    requests = None

try:
    import certifi
    import websockets
except Exception:  # pragma: no cover
    websockets = None
    certifi = None

WS_URL = "wss://openws.work.weixin.qq.com"
WEBHOOK_BASE = "https://qyapi.weixin.qq.com/cgi-bin/webhook"


class WeComError(Exception):
    pass


class WeComTimeoutError(WeComError):
    """等待企微回执或网络请求超时：无法确认对方是否已收到消息，需标记为结果不明。"""


def format_wecom_markdown(content, preserve_newlines=True):
    """企微智能机器人/Webhook Markdown 通道防吞换行保护：
    CommonMark 会把单个换行折叠成空格，导致手机端发车信息挤成一团；
    在普通文本行末尾补齐两个空格（Markdown 硬换行）即可保证逐行清晰显示。
    """
    text = str(content or "").replace("\r\n", "\n").replace("\r", "\n")
    if not preserve_newlines or "\n" not in text:
        return text
    lines = text.split("\n")
    out = []
    total = len(lines)
    for idx, ln in enumerate(lines):
        if idx == total - 1:
            out.append(ln)
            continue
        nxt = lines[idx + 1]
        s = ln.strip()
        if (not s or not nxt.strip() or ln.endswith("  ")
                or s.startswith("#") or s.startswith(">") or s.startswith("---")
                or s.startswith("```")):
            out.append(ln)
        else:
            out.append(ln + "  ")
    return "\n".join(out)


def _require_live():
    """所有真实发送出口的总闸：测试模式下直接拒绝。"""
    if not runtime_env.is_live():
        raise WeComError(runtime_env.TEST_MODE_MESSAGE)


def _ssl_context():
    if certifi:
        return ssl.create_default_context(cafile=certifi.where())
    return ssl.create_default_context()


# ===================== 群机器人 Webhook =====================

def webhook_key(url):
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlparse((url or "").strip()).query)
        key = (q.get("key") or [""])[0]
        return key.strip()
    except Exception:
        return ""


def webhook_send_markdown(url, content, timeout=15):
    _require_live()
    if requests is None:
        raise WeComError("缺少 requests 依赖")
    key = webhook_key(url)
    if not key:
        raise WeComError("Webhook 地址无效（未找到 key 参数）")
    formatted = format_wecom_markdown(content)
    text = formatted.encode("utf-8")[:4000].decode("utf-8", "ignore")
    try:
        r = requests.post("%s/send?key=%s" % (WEBHOOK_BASE, key),
                          json={"msgtype": "markdown", "markdown": {"content": text}}, timeout=timeout)
    except requests.Timeout as exc:
        raise WeComTimeoutError("群机器人请求超时，请核对企微群确认是否已发出：%s" % exc)
    j = r.json()
    if int(j.get("errcode") or 0) != 0:
        raise WeComError("群机器人消息发送失败：%s（%s）" % (j.get("errmsg"), j.get("errcode")))
    return True


def webhook_send_file(url, path, timeout=30):
    _require_live()
    if requests is None:
        raise WeComError("缺少 requests 依赖")
    key = webhook_key(url)
    if not key:
        raise WeComError("Webhook 地址无效（未找到 key 参数）")
    with open(path, "rb") as f:
        data = f.read()
    r = requests.post("%s/upload_media?key=%s&type=file" % (WEBHOOK_BASE, key),
                      files={"media": (os.path.basename(path), data, "application/octet-stream")}, timeout=timeout)
    j = r.json()
    if int(j.get("errcode") or 0) != 0:
        raise WeComError("群机器人上传文件失败：%s（%s）" % (j.get("errmsg"), j.get("errcode")))
    media_id = j.get("media_id")
    if not media_id:
        raise WeComError("群机器人上传文件失败：未返回 media_id")
    r = requests.post("%s/send?key=%s" % (WEBHOOK_BASE, key),
                      json={"msgtype": "file", "file": {"media_id": media_id}}, timeout=timeout)
    j = r.json()
    if int(j.get("errcode") or 0) != 0:
        raise WeComError("群机器人发送文件失败：%s（%s）" % (j.get("errmsg"), j.get("errcode")))
    return True


# ===================== 智能机器人长连接 =====================

class WeComBot:
    def __init__(self, bot_id, secret, on_command=None, on_event=None, ws_url=WS_URL, logger=None):
        self.bot_id = bot_id
        self.secret = secret
        self.ws_url = ws_url
        self.on_command = on_command
        self.on_event = on_event
        self._logger = logger or (lambda *a, **k: None)
        self.state = "idle"  # idle / connecting / connected / error / disabled
        self.last_error = ""
        self.connected_at = 0
        self.reconnect_count = 0
        self._ws = None
        self._pending = {}
        self._last_pong = 0
        self._authed = False
        self._stopped = False
        self._auth_failed = False

    # ---------- 连接维护 ----------
    async def run(self):
        _require_live()
        self._stopped = False
        attempt = 0
        while not self._stopped:
            self.state = "connecting"
            self._auth_failed = False
            session_ok = False
            try:
                connect_kwargs = dict(ping_interval=None, close_timeout=5, max_size=16 * 1024 * 1024)
                if str(self.ws_url).lower().startswith("wss://"):
                    connect_kwargs["ssl"] = _ssl_context()
                async with websockets.connect(self.ws_url, **connect_kwargs) as ws:
                    self._ws = ws
                    self._authed = False
                    self._pending = {}
                    self._last_pong = time.time()
                    req_id = "aibot_subscribe_" + uuid.uuid4().hex[:12]
                    await ws.send(json.dumps({
                        "cmd": "aibot_subscribe",
                        "headers": {"req_id": req_id},
                        "body": {"bot_id": self.bot_id, "secret": self.secret},
                    }))
                    hb_task = asyncio.create_task(self._heartbeat(ws))
                    try:
                        async for raw in ws:
                            self._handle_raw(raw)
                            if self._authed:
                                session_ok = True
                    except Exception as exc:
                        if not self._stopped:
                            self.last_error = str(exc) or type(exc).__name__
                    finally:
                        hb_task.cancel()
                        try:
                            await hb_task
                        except BaseException:
                            pass
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not self._stopped:
                    self.last_error = str(exc) or type(exc).__name__
            finally:
                self._fail_pending("连接已断开")
                self._ws = None
                self._authed = False
                if not self._stopped and self.state != "error":
                    self.state = "disconnected"
            if self._stopped:
                break
            self.reconnect_count += 1
            if session_ok:
                attempt = 0
            attempt += 1
            if self._auth_failed:
                self.state = "error"
                delay = 30
            else:
                delay = min(2 ** min(attempt, 4), 30)
            await asyncio.sleep(delay)

    async def stop_async(self):
        self._stopped = True
        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

    async def _heartbeat(self, ws):
        last_tick = time.time()
        try:
            while True:
                await asyncio.sleep(30)
                if self._stopped:
                    return
                now = time.time()
                # 电脑休眠/睡眠唤醒后墙钟会出现明显跳跃：旧长连接一般已失效，立即重连拿新连接
                if now - last_tick > 60:
                    self._logger("heartbeat clock jump %.0fs (system sleep/resume), reconnecting ws" % (now - last_tick))
                    try:
                        await ws.close()
                    except Exception:
                        pass
                    return
                last_tick = now
                if now - self._last_pong > 75:
                    self._logger("heartbeat timeout, closing ws")
                    try:
                        await ws.close()
                    except Exception:
                        pass
                    return
                try:
                    await ws.send(json.dumps({"cmd": "ping", "headers": {"req_id": "ping_" + uuid.uuid4().hex[:12]}}))
                except Exception:
                    return
        except asyncio.CancelledError:
            return

    def _handle_raw(self, raw):
        try:
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", "replace")
            frame = json.loads(raw)
        except Exception:
            return
        if not isinstance(frame, dict):
            return
        cmd = frame.get("cmd")
        if cmd == "aibot_msg_callback":
            if self.on_command:
                asyncio.create_task(self._safe_call(self.on_command, frame))
            return
        if cmd == "aibot_event_callback":
            if self.on_event:
                asyncio.create_task(self._safe_call(self.on_event, frame))
            return
        hdr = frame.get("headers") or {}
        req_id = hdr.get("req_id") or ""
        if req_id.startswith("ping"):
            self._last_pong = time.time()
            return
        if req_id.startswith("aibot_subscribe"):
            errcode = frame.get("errcode")
            if int(errcode or 0) == 0:
                self._authed = True
                self.state = "connected"
                self.last_error = ""
                self.connected_at = time.time()
                self._last_pong = time.time()
                self._logger("wecom bot authenticated")
            else:
                self._auth_failed = True
                self.last_error = "鉴权失败：%s（errcode=%s）" % (frame.get("errmsg"), errcode)
                self.state = "error"
                self._logger("wecom bot auth failed: %s" % self.last_error)
                asyncio.create_task(self._close_ws())
            return
        fut = self._pending.pop(req_id, None)
        if fut is not None and not fut.done():
            fut.set_result(frame)

    async def _close_ws(self):
        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

    def _fail_pending(self, reason):
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(WeComError(reason))
        self._pending.clear()

    async def _safe_call(self, fn, frame):
        try:
            res = fn(frame)
            if asyncio.iscoroutine(res):
                await res
        except Exception as exc:
            self._logger("wecom handler error: %s" % exc)

    # ---------- 发送能力 ----------
    async def _request(self, cmd, body, req_id=None, timeout=20):
        _require_live()
        ws = self._ws
        if ws is None or not self._authed:
            raise WeComError("企业微信机器人未连接")
        req_id = req_id or ("%s_%s" % (cmd, uuid.uuid4().hex[:12]))
        fut = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        try:
            await ws.send(json.dumps({"cmd": cmd, "headers": {"req_id": req_id}, "body": body}, ensure_ascii=False))
            try:
                frame = await asyncio.wait_for(fut, timeout=timeout)
            except asyncio.TimeoutError:
                raise WeComTimeoutError("等待企业微信回执超时（%s），无法确认是否已送达" % cmd)
        finally:
            self._pending.pop(req_id, None)
        errcode = frame.get("errcode")
        try:
            errcode_int = int(errcode or 0)
        except Exception:
            errcode_int = 0
        if errcode_int != 0:
            raise WeComError("企业微信接口失败（%s）：%s（errcode=%s）" % (cmd, frame.get("errmsg"), errcode))
        return frame

    async def reply_markdown(self, req_id, content):
        return await self._request("aibot_respond_msg",
                                   {"msgtype": "markdown", "markdown": {"content": format_wecom_markdown(content)}},
                                   req_id=req_id)

    async def reply_file(self, req_id, media_id):
        return await self._request("aibot_respond_msg",
                                   {"msgtype": "file", "file": {"media_id": media_id}}, req_id=req_id)

    async def send_markdown(self, chatid, content):
        return await self._request("aibot_send_msg",
                                   {"chatid": chatid, "msgtype": "markdown",
                                    "markdown": {"content": format_wecom_markdown(content)}})

    async def send_file(self, chatid, media_id):
        return await self._request("aibot_send_msg",
                                   {"chatid": chatid, "msgtype": "file", "file": {"media_id": media_id}})

    async def upload_file(self, path):
        with open(path, "rb") as f:
            data = f.read()
        if len(data) > 20 * 1024 * 1024:
            raise WeComError("文件超过 20MB，无法通过企业微信发送")
        chunk_size = 400 * 1024
        chunks = [data[i:i + chunk_size] for i in range(0, len(data), chunk_size)] or [b""]
        md5 = hashlib.md5(data).hexdigest()
        frame = await self._request("aibot_upload_media_init", {
            "type": "file",
            "filename": os.path.basename(path),
            "total_size": len(data),
            "total_chunks": len(chunks),
            "md5": md5,
        })
        upload_id = (frame.get("body") or {}).get("upload_id")
        if not upload_id:
            raise WeComError("上传文件失败：未返回 upload_id")
        for idx, chunk in enumerate(chunks):
            await self._request("aibot_upload_media_chunk", {
                "upload_id": upload_id,
                "chunk_index": idx,
                "base64_data": base64.b64encode(chunk).decode("ascii"),
            }, timeout=30)
        frame = await self._request("aibot_upload_media_finish", {"upload_id": upload_id}, timeout=30)
        media_id = (frame.get("body") or {}).get("media_id")
        if not media_id:
            raise WeComError("上传文件失败：未返回 media_id")
        return media_id


# ===================== 后台服务线程 =====================

class WeComService(threading.Thread):
    """在独立线程的事件循环里维护智能机器人长连接，支持配置变更后重连。"""

    def __init__(self, get_config, on_command=None, on_event=None, logger=None):
        super().__init__(name="WeComService", daemon=True)
        self._get_config = get_config
        self._on_command = on_command
        self._on_event = on_event
        self._logger = logger or (lambda *a, **k: None)
        self.loop = None
        self.bot = None
        self._wake = None

    def run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._main())
        except Exception as exc:
            self._logger("wecom service loop stopped: %s" % exc)

    async def _main(self):
        self._wake = asyncio.Event()
        while True:
            cfg = self._get_config() or {}
            bot_id = str(cfg.get("botId") or "").strip()
            secret = str(cfg.get("secret") or "").strip()
            if runtime_env.is_live() and bot_id and secret and websockets is not None:
                bot = WeComBot(bot_id, secret, on_command=self._on_command, on_event=self._on_event,
                               logger=self._logger)
                self.bot = bot
                self._wake.clear()
                run_task = asyncio.create_task(bot.run())
                wake_task = asyncio.create_task(self._wake.wait())
                try:
                    done, pending = await asyncio.wait({run_task, wake_task}, return_when=asyncio.FIRST_COMPLETED)
                    if wake_task in done and run_task in pending:
                        await bot.stop_async()
                        try:
                            await asyncio.wait_for(run_task, timeout=3)
                        except BaseException:
                            run_task.cancel()
                    elif run_task in done:
                        wake_task.cancel()
                finally:
                    for t in (run_task, wake_task):
                        if not t.done():
                            t.cancel()
                self.bot = None
            else:
                self.bot = None
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=3)
                except asyncio.TimeoutError:
                    pass

    def reload(self):
        """配置变更后调用：断开旧连接并按新配置重连。"""
        if self.loop and self._wake:
            try:
                self.loop.call_soon_threadsafe(self._wake.set)
            except Exception:
                pass

    def status(self):
        bot = self.bot
        if not runtime_env.is_live():
            return {"configured": False, "state": "test", "lastError": runtime_env.TEST_MODE_MESSAGE,
                    "connectedAt": 0, "reconnectCount": 0}
        if websockets is None:
            return {"configured": False, "state": "disabled", "lastError": "未安装 websockets 依赖",
                    "connectedAt": 0, "reconnectCount": 0}
        if not bot:
            return {"configured": False, "state": "disabled", "lastError": "", "connectedAt": 0,
                    "reconnectCount": 0}
        return {
            "configured": True,
            "state": bot.state,
            "lastError": bot.last_error,
            "connectedAt": bot.connected_at,
            "reconnectCount": bot.reconnect_count,
        }

    def call(self, fn, timeout=30):
        """在机器人事件循环中执行协程函数 fn(bot)，同步等待结果。"""
        if not self.loop or not self.bot:
            raise WeComError("企业微信智能机器人未连接")
        fut = asyncio.run_coroutine_threadsafe(fn(self.bot), self.loop)
        return fut.result(timeout=timeout)
