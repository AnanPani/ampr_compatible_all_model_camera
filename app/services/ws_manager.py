"""
WebSocket connection manager
จัดการ broadcast ANPR event ไปหา client ที่กำลังเปิดหน้าเว็บ
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from fastapi import WebSocket

logger = logging.getLogger(__name__)


class WSManager:
    def __init__(self):
        self.connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket):
        await ws.accept()
        async with self._lock:
            self.connections.add(ws)
        logger.info("WS client connected. total=%d", len(self.connections))

    async def disconnect(self, ws: WebSocket):
        async with self._lock:
            self.connections.discard(ws)
        logger.info("WS client disconnected. total=%d", len(self.connections))

    async def broadcast(self, payload: dict[str, Any]):
        """ส่งข้อความ JSON ไปหาทุก client. ตัด client ที่หลุดออก"""
        if not self.connections:
            return
        data = json.dumps(payload, default=str, ensure_ascii=False)
        dead: list[WebSocket] = []
        async with self._lock:
            connections = list(self.connections)
        for ws in connections:
            try:
                await ws.send_text(data)
            except Exception as e:
                logger.warning("WS send failed: %s", e)
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self.connections.discard(ws)


ws_manager = WSManager()
