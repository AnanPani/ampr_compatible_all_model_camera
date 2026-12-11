"""
RTSP live frame grabber
=======================
เปิด RTSP ค้างไว้เป็น background thread ต่อ 1 URL แล้วอ่าน "เฟรมล่าสุด" เก็บใน memory
(เป็น JPEG) — ให้ endpoint /snapshot ดึงไปโชว์ในหน้า "ภาพสดจากกล้อง" ได้ทันที
โดยไม่ต้องเปิด/ปิด RTSP ใหม่ทุก request (ซึ่งช้า)

ใช้ OpenCV (cv2) — ถ้าไม่มี cv2 จะคืน None (ระบบ fallback ไปใช้ภาพ push ล่าสุด)
auto-reconnect เมื่อหลุด, และหยุด grabber เองถ้าไม่มีคนขอเฟรมเกิน IDLE_TIMEOUT
"""
from __future__ import annotations

import logging
import os
import threading
import time

# timeout ของ ffmpeg backend (กันค้างเมื่อ RTSP มีปัญหา)
os.environ.setdefault(
    "OPENCV_FFMPEG_CAPTURE_OPTIONS",
    "rtsp_transport;tcp|stimeout;5000000|max_delay;500000",
)
# ลดสแปม log ของ FFmpeg (เช่น "non-existing PPS", "no frame!" ตอนเริ่มสตรีมก่อนเจอ keyframe)
# 8 = AV_LOG_FATAL -> ซ่อน error/warning ที่ไม่ต้องสนใจ ตั้งก่อน import cv2
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "8")

try:
    import cv2
    HAS_CV2 = True
    try:
        cv2.setLogLevel(0)   # ปิด log ฝั่ง OpenCV เอง ([WARN]...)
    except Exception:  # noqa: BLE001
        pass
except ImportError:  # pragma: no cover
    HAS_CV2 = False

logger = logging.getLogger(__name__)

IDLE_TIMEOUT = 60.0      # วินาที — ไม่มีคนขอเฟรมเกินนี้ -> หยุด grabber (ปิด RTSP)
FIRST_FRAME_WAIT = 3.0   # วินาที — รอเฟรมแรกสูงสุดเท่านี้ (ตอนเพิ่งเริ่ม)
JPEG_QUALITY = 88       # คุณภาพ JPEG ของภาพสด (สูงขึ้น = คมขึ้น เบลอน้อยลง)

_lock = threading.Lock()
_grabbers: dict[str, "_Grabber"] = {}


class _Grabber:
    def __init__(self, url: str):
        self.url = url
        self.frame: bytes | None = None      # JPEG ล่าสุด
        self.last_req = time.monotonic()
        self.alive = True
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _run(self):
        while self.alive:
            cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG)
            if not cap.isOpened():
                cap.release()
                if time.monotonic() - self.last_req > IDLE_TIMEOUT:
                    break
                time.sleep(2.0)
                continue
            try:
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)   # ดึงเฉพาะเฟรมล่าสุด ลด latency
            except Exception:  # noqa: BLE001
                pass
            logger.info("RTSP grabber connected: %s", _mask(self.url))
            fails = 0
            last_store = 0.0
            while self.alive:
                # อ่านต่อเนื่อง (cap.read บล็อกรอเฟรมถัดไป = วิ่งตาม fps จริงของกล้อง)
                # ทำให้ decoder sync กับ keyframe ได้ไว และไม่สะสม buffer
                ok, frm = cap.read()
                if not ok or frm is None:
                    fails += 1
                    if fails > 50:
                        break               # หลุดจริง -> ออกไป reconnect
                    time.sleep(0.03)
                    continue
                fails = 0
                now = time.monotonic()
                if now - last_store >= 0.2:  # encode เก็บ ~5 fps พอสำหรับ snapshot polling
                    try:
                        ok2, buf = cv2.imencode(".jpg", frm,
                                                [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
                        if ok2:
                            self.frame = buf.tobytes()
                    except Exception:  # noqa: BLE001
                        pass
                    last_store = now
                if now - self.last_req > IDLE_TIMEOUT:
                    break
            cap.release()
            if time.monotonic() - self.last_req > IDLE_TIMEOUT:
                break
        self.alive = False
        with _lock:
            if _grabbers.get(self.url) is self:
                _grabbers.pop(self.url, None)
        logger.info("RTSP grabber stopped: %s", _mask(self.url))


def _mask(url: str) -> str:
    # ซ่อนรหัสผ่านใน log: rtsp://user:pass@host -> rtsp://user:***@host
    try:
        head, rest = url.split("://", 1)
        if "@" in rest and ":" in rest.split("@", 1)[0]:
            cred, host = rest.split("@", 1)
            user = cred.split(":", 1)[0]
            return f"{head}://{user}:***@{host}"
    except Exception:  # noqa: BLE001
        pass
    return url


def get_frame(url: str | None, wait_first: bool = True) -> bytes | None:
    """คืน JPEG เฟรมล่าสุดจาก RTSP (เริ่ม grabber อัตโนมัติถ้ายังไม่มี)
    คืน None ถ้า: ไม่มี cv2 / url ว่าง / ยังต่อกล้องไม่ได้
    """
    if not HAS_CV2 or not url:
        return None
    with _lock:
        g = _grabbers.get(url)
        if g is None or not g.alive:
            g = _Grabber(url)
            _grabbers[url] = g
        g.last_req = time.monotonic()

    if g.frame is None and wait_first:
        deadline = time.monotonic() + FIRST_FRAME_WAIT
        while g.frame is None and g.alive and time.monotonic() < deadline:
            time.sleep(0.1)
    return g.frame


def available() -> bool:
    return HAS_CV2
