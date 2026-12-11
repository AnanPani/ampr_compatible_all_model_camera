"""
RTSP auto-discovery service
===========================
หา RTSP URL ที่ใช้ได้ของกล้องแบบ "อัตโนมัติ" โดยไล่ลอง path ยอดนิยมของกล้อง
LPR/IP ตระกูลต่าง ๆ (Excelsoo/Hisilicon/Dahua/Hikvision-like) แล้วคืนอันแรกที่
เปิดได้ + ดึงเฟรมได้จริง — ทำงานฝั่ง server เพื่อให้เรียกจากปุ่มในหน้า Settings ได้
(ช่างติดตั้งไม่ต้องรัน CLI เอง)

ใช้ OpenCV (cv2) ที่ติดตั้งอยู่แล้ว — ไม่ต้องมี ffmpeg ในเครื่อง
"""
from __future__ import annotations

import logging
import os
import socket
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote

# ตั้ง timeout ของ ffmpeg backend ก่อน import cv2 (กัน URL ผิดค้างนาน)
os.environ.setdefault(
    "OPENCV_FFMPEG_CAPTURE_OPTIONS",
    "rtsp_transport;tcp|stimeout;2500000|max_delay;500000",
)

try:
    import cv2
    HAS_CV2 = True
except ImportError:  # pragma: no cover
    HAS_CV2 = False

logger = logging.getLogger(__name__)

# path ที่ลอง — เรียงจาก "พบบ่อยสุด" ไปน้อย (เจอเร็วก็หยุด)
CANDIDATE_PATHS = [
    "/cam/realmonitor?channel=1&subtype=0",   # Dahua-like (หลายรุ่นจีนใช้)
    "/0", "/1", "/11", "/12",
    "/h264/ch1/main/av_stream",                # Hikvision-like
    "/Streaming/Channels/101",
    "/stream0", "/stream1", "/stream",
    "/live", "/live/0", "/live/1", "/live/main", "/live/ch0",
    "/ch0", "/ch1", "/ch0_0.264", "/ch01.264",
    "/h264", "/h264/ch1/sub/av_stream",
    "/media/video1", "/video1", "/video.h264",
    "/av0_0", "/av0_1", "/profile1", "/profile2",
    "",                                         # rtsp://ip:554 เฉย ๆ
]
DEFAULT_RTSP_PORTS = (554,)


def build_url(ip: str, port: int, user: str, pwd: str, path: str) -> str:
    cred = f"{quote(user, safe='')}:{quote(pwd, safe='')}@" if user else ""
    if path and not path.startswith(("/", "?")):
        path = "/" + path
    return f"rtsp://{cred}{ip}:{port}{path}"


def mask_url(url: str, pwd: str) -> str:
    """ซ่อนรหัสผ่านใน URL สำหรับ log/แสดงผล"""
    if pwd:
        return url.replace(quote(pwd, safe=""), "***").replace(pwd, "***")
    return url


def _try_open(url: str, timeout_ms: int = 5000) -> tuple[bool, tuple | None, "any"]:
    """เปิด RTSP + อ่าน 1 เฟรม — คืน (ok, (h,w), frame)"""
    if not HAS_CV2:
        return False, None, None
    cap = None
    try:
        cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG, params=[
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, timeout_ms,
            cv2.CAP_PROP_READ_TIMEOUT_MSEC, timeout_ms,
        ])
        if not cap.isOpened():
            return False, None, None
        ok, frame = cap.read()
        if ok and frame is not None and getattr(frame, "size", 0) > 0:
            return True, frame.shape[:2], frame
        return False, None, None
    except Exception as e:  # noqa: BLE001
        logger.debug("rtsp probe %s -> %s", url, e)
        return False, None, None
    finally:
        if cap is not None:
            cap.release()


def _port_open(ip: str, port: int, timeout: float = 1.5) -> bool:
    """เช็คเร็ว ๆ ว่าพอร์ต RTSP เปิดอยู่ไหม (กันรอ ffmpeg นานตอนกล้องปิด RTSP)"""
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe(ip: str, user: str = "admin", pwd: str = "",
          ports=DEFAULT_RTSP_PORTS, timeout: float = 2.5,
          max_workers: int = 5, save_preview_to: str | None = None) -> dict:
    """ค้นหา RTSP URL ที่ใช้ได้ของกล้องตัวเดียว — คืน dict:
      {ok, url, masked_url, width, height, tried, preview_path?, reason?}
    save_preview_to: ถ้าระบุ dir จะเซฟภาพตัวอย่าง (JPEG) ไว้ให้ UI โชว์ยืนยัน
    """
    if not HAS_CV2:
        return {"ok": False, "tried": 0, "reason": "ไม่มี OpenCV (cv2) ในเครื่อง"}

    # precheck: ถ้าไม่มีพอร์ต RTSP ไหนเปิดเลย -> ตอบทันที (ไม่ต้องรอ ffmpeg ไล่ทุก path)
    open_ports = [p for p in ports if _port_open(ip, p)]
    if not open_ports:
        plist = "/".join(str(p) for p in ports)
        return {"ok": False, "tried": 0,
                "reason": f"พอร์ต RTSP ({plist}) ไม่เปิด — เช็คว่ากล้องเปิด RTSP ไหม / IP ถูกไหม"}
    ports = open_ports

    timeout_ms = int(timeout * 1000)
    urls = [(build_url(ip, p, user, pwd, path), path)
            for p in ports for path in CANDIDATE_PATHS]

    found: dict | None = None
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(_try_open, url, timeout_ms): (url, path) for url, path in urls}
        for fut in as_completed(futs):
            url, path = futs[fut]
            try:
                ok, shape, frame = fut.result()
            except Exception:  # noqa: BLE001
                ok, shape, frame = False, None, None
            if ok and found is None:
                h, w = shape
                found = {"ok": True, "url": url, "masked_url": mask_url(url, pwd),
                         "path": path, "width": int(w), "height": int(h),
                         "tried": len(urls)}
                logger.info("RTSP found for %s -> %s (%dx%d)",
                            ip, mask_url(url, pwd), w, h)
                if save_preview_to and frame is not None:
                    try:
                        import uuid
                        from pathlib import Path
                        fname = f"rtsp_preview_{ip.replace('.', '_')}_{uuid.uuid4().hex[:6]}.jpg"
                        cv2.imwrite(str(Path(save_preview_to) / fname), frame)
                        found["preview_path"] = f"/static/snapshots/{fname}"
                    except Exception as e:  # noqa: BLE001
                        logger.debug("save preview failed: %s", e)
                break  # เจอแล้วพอ (future ที่เหลือปล่อยจบเอง)

    if found:
        return found
    return {"ok": False, "tried": len(urls),
            "reason": "ไม่เจอ path ที่ใช้ได้ — เช็คว่ากล้องเปิด RTSP ไหม / พอร์ตถูกไหม / user-pass ถูกไหม"}
