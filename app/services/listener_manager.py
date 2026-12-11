"""
Listener Manager
================
กล้อง Hikvision DS-TMC200-E1 ทำงานแบบ "push" (ISAPI — multipart/form-data POST ที่ path
ตั้งเองในหน้ากล้อง) — กล้อง POST event มาเองที่ app/routers/hikvision_push.py จึง "ไม่มี"
pull worker / background thread

คงคลาส + เมธอดสาธารณะเดิมไว้ (start_all / start_camera / stop_camera / reload_camera)
เพื่อให้ caller เดิม (main.py lifespan, cameras.py) เรียกได้โดยไม่ต้องแก้ — แต่เป็น no-op
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class ListenerManager:
    def __init__(self):
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def attach_loop(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop

    # --------------------------------------------------------
    # push-only: ไม่มี thread ให้ start/stop — เก็บ interface ไว้เฉย ๆ
    # --------------------------------------------------------
    def start_all(self):
        logger.info("Hikvision ISAPI push mode — no pull listener threads to start")

    def start_camera(self, key: str):
        logger.debug("start_camera(%s) no-op (push mode)", key)

    def stop_camera(self, key: str):
        logger.debug("stop_camera(%s) no-op (push mode)", key)

    def reload_camera(self, key: str):
        logger.debug("reload_camera(%s) no-op (push mode)", key)


# singleton instance
listener_manager = ListenerManager()
