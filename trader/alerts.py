"""التنبيهات: داخل التطبيق دائمًا، و(اختياريًا) تيليجرام أو Webhook من إعداداتك أنت.

لا يُنشئ البرنامج أي حساب. لتفعيل تيليجرام: أنشئ بوتًا عبر @BotFather بنفسك،
ثم ضع bot_token و chat_id في config.json أو من صفحة الإعدادات.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from typing import Deque, List

ICONS = {"signal": "🔔", "entry": "🟢", "exit": "🔴", "skip": "⚪", "info": "ℹ️", "error": "⚠️"}


class AlertHub:
    def __init__(self, cfg: dict, history: List[dict] = None):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.items: Deque[dict] = deque(history or [], maxlen=300)
        self.next_id = (max((a["id"] for a in self.items), default=0) + 1)
        self.last_errors: Deque[str] = deque(maxlen=10)

    def _channels(self) -> dict:
        return self.cfg.get("alerts", {})

    def push(self, event: dict, external: bool = True) -> dict:
        with self.lock:
            item = dict(event)
            item["id"] = self.next_id
            item["created"] = int(time.time())
            self.next_id += 1
            self.items.append(item)
        ch = self._channels()
        wanted = set(ch.get("types", ["signal", "entry", "exit"]))
        if external and item.get("type") in wanted | {"test"}:
            threading.Thread(target=self._send_external, args=(item,), daemon=True).start()
        return item

    def since(self, last_id: int) -> List[dict]:
        with self.lock:
            return [a for a in self.items if a["id"] > last_id]

    def recent(self, n: int = 100) -> List[dict]:
        with self.lock:
            return list(self.items)[-n:]

    def format_text(self, item: dict) -> str:
        icon = ICONS.get(item.get("type"), "•")
        src = self.cfg.get("_source_label", "")
        tail = f"\nالمصدر: {src}" if src else ""
        return f"{icon} Saudi AI Trader V4 (تداول ورقي)\n{item.get('time', '')}\n{item.get('text', '')}{tail}"

    def _send_external(self, item: dict) -> None:
        ch = self._channels()
        text = self.format_text(item)
        tg = ch.get("telegram", {})
        if tg.get("enabled") and tg.get("bot_token") and tg.get("chat_id"):
            try:
                url = f"https://api.telegram.org/bot{tg['bot_token']}/sendMessage"
                data = urllib.parse.urlencode({"chat_id": tg["chat_id"], "text": text}).encode()
                urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=15).read()
            except Exception as e:  # noqa: BLE001
                self.last_errors.append(f"تيليجرام: {type(e).__name__}")
        wh = ch.get("webhook", {})
        if wh.get("enabled") and wh.get("url"):
            try:
                body = json.dumps({"text": text, "event": item}, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(wh["url"], data=body, headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=15).read()
            except Exception as e:  # noqa: BLE001
                self.last_errors.append(f"Webhook: {type(e).__name__}")
