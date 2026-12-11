"""
Hikvision DS-TMC200-E1 ANPR Camera Client
==========================================
Client สำหรับกล้องอ่านป้าย Hikvision DS-TMC200-E1 (ANPR Barrier Vehicle Detection Unit)
— protocol ISAPI (Digest auth)

ต่างจาก Dahua ITC เดิมตรงที่:
  1) Push เป็น multipart/form-data (XML "EventNotificationAlert" + รูปแนบ) ไปที่ path
     ที่ตั้งเองในหน้ากล้อง (Configuration -> Network -> Advanced Settings ->
     Notify Surveillance Center) ต่างจาก Dahua ที่ต่อ URI คงที่ตามสเปกเอง
     (ดู app/routers/hikvision_push.py)
  2) "เปิด/ปิด/หยุดไม้กั้น" ไม่มี field แบบ OpenStrobe ฝังใน push ack — ต้องยิง ISAPI
     /ISAPI/ITC/Entrance/barrierGateCtrl ตรง ๆ ทุกครั้ง ทั้งตอน auto-open (รับ push) และ
     manual (ปุ่ม/แตะบัตร) — endpoint นี้เป็นสเปกทางการของกล้อง ANPR ตระกูลนี้โดยเฉพาะ
     ("Fast guide for ANPR of TCG camera via ISAPI", Hikvision) รับ operation ตรงตัวเป็น
     on/off/stop/locked (ตรงกับ BarrierControl.operation ของระบบนี้อยู่แล้ว)
  3) Snapshot ดึงตรงผ่าน ISAPI /ISAPI/Streaming/channels/{ch}01/picture (pull ได้จริง
     เหมือน Dahua)

อ้างอิง: Hikvision ISAPI (Intelligent Security API) — "Fast guide for ANPR of TCG camera
via ISAPI" (barrierGateCtrl), Streaming/System modules
"""
from __future__ import annotations

import logging
import socket
import threading
import time

import requests
from requests.auth import HTTPDigestAuth

logger = logging.getLogger(__name__)


# ====================================================================
# online tracking + last frame (fallback เวลา pull สดไม่ได้ เช่น network ช่วงสั้น ๆ)
# ====================================================================
_seen_lock = threading.Lock()
_last_seen: dict[str, float] = {}        # ip -> monotonic ของ push ล่าสุด
_last_frame: dict[str, bytes] = {}       # ip -> ภาพ scene ล่าสุดที่กล้อง push มาตอนอ่านป้าย
_ONLINE_WINDOW = 60.0                     # วินาที — เห็น push ภายในนี้ = online


def mark_seen(ip: str | None, frame: bytes | None = None) -> None:
    """push handler เรียกทุกครั้งที่รับ push — อัปเดต online + เก็บภาพล่าสุด (fallback)"""
    if not ip:
        return
    now = time.monotonic()
    with _seen_lock:
        _last_seen[ip] = now
        if frame:
            _last_frame[ip] = frame


def _recently_seen(ip: str | None) -> bool:
    if not ip:
        return False
    with _seen_lock:
        last = _last_seen.get(ip)
    return last is not None and (time.monotonic() - last) <= _ONLINE_WINDOW


def get_last_frame(ip: str | None) -> bytes | None:
    if not ip:
        return None
    with _seen_lock:
        return _last_frame.get(ip)


# ====================================================================
# Barrier gate control — /ISAPI/ITC/Entrance/barrierGateCtrl เป็น endpoint ทางการของกล้อง
# ANPR ตระกูลนี้ (ยืนยันจากเอกสาร Hikvision "Fast guide for ANPR of TCG camera via ISAPI"
# และจาก probe จริงกับ DS-TMC200-E1: /ISAPI/System/IO/outputs/1 มีจริงแต่ IOUseType เป็น
# "whiteLight" (ไฟส่องสว่าง) ไม่ใช่ relay ไม้กั้น — ต้องใช้ endpoint นี้เท่านั้น)
#
# body: <barrietGateOper> สะกดแบบนี้จริงตามสเปก (typo ของ Hikvision เอง ไม่ใช่ตัวเรา) รับค่า
# "on"/"off"/"stop"/"locked" ตรงกับ BarrierControl.operation ของระบบนี้พอดี — on=เปิด,
# off=ปิด, stop=หยุดระหว่างเปิด/ปิด, locked=ล็อกไม้กั้น
#
# fallback (IO output trigger / AccessControl door) เผื่อเฟิร์มแวร์บางรุ่นไม่รองรับ endpoint
# ข้างต้น — ใช้ได้เฉพาะตอน "เปิด" เท่านั้น (ไม่มีแนวคิด off/stop/locked ใน endpoint พวกนี้)
# ====================================================================
_cgi_lock = threading.Lock()
_cgi_ok_cache: dict[str, tuple[str, str]] = {}   # "ip:port" -> (path, body) ที่เคยสำเร็จ


def _barrier_gate_ctrl_xml(gate: int, operation: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<BarrierGateCtrl version="2.0" xmlns="http://www.isapi.org/ver20/XMLSchema">'
        f"<barrietGateNum>{gate}</barrietGateNum>"
        "<BarrierGateCtrlList>"
        f"<barrietGateOper>{operation}</barrietGateOper>"
        "</BarrierGateCtrlList>"
        "</BarrierGateCtrl>"
    )


def _io_body(state: str) -> str:
    return f"<IOPortData><outputState>{state}</outputState></IOPortData>"


def _open_fallback_candidates(channel: int, gate: int) -> list[tuple[str, str]]:
    plain = str(gate)
    chained = f"{channel}{gate:02d}"   # เช่น channel=1, gate=1 -> "101"
    door_body = "<RemoteControlDoor><cmd>open</cmd></RemoteControlDoor>"
    return [
        (f"/ISAPI/System/IO/outputs/{plain}/trigger", _io_body("high")),
        (f"/ISAPI/System/IO/outputs/{chained}/trigger", _io_body("high")),
        (f"/ISAPI/AccessControl/RemoteControl/door/{plain}", door_body),
        (f"/ISAPI/AccessControl/RemoteControl/door/{chained}", door_body),
    ]


# ====================================================================
class HikvisionClient:
    """Hikvision ISAPI client — public API ตรงกับ DahuaITSClient เดิมทุกประการ
    (get_snapshot / control_barrier / ping / diagnose) เพื่อให้ router/anpr_listener
    เดิมสลับมาใช้ได้โดยแก้แค่ import
    """

    def __init__(self, ip: str, port: int, username: str = "admin",
                 password: str = "", timeout: int = 10, rtsp_url: str | None = None,
                 channel: int = 1):
        self.ip = ip
        self.port = port
        self.username = username
        self.password = password
        self.timeout = timeout
        self.rtsp_url = rtsp_url
        self.channel = channel

    def _auth(self) -> HTTPDigestAuth:
        return HTTPDigestAuth(self.username, self.password)

    def _base(self) -> str:
        return f"http://{self.ip}:{self.port}"

    # ----------------------------------------------------------------
    # 1. Snapshot — pull ตรงจากกล้องก่อน (สดสุด) แล้วค่อย fallback
    # ----------------------------------------------------------------
    def get_snapshot(self, channel: int | None = None) -> bytes:
        """คืน JPEG ภาพสด:
          1) Hikvision ISAPI picture CGI (pull ตรง)
          2) RTSP (ถ้าตั้ง rtsp_url ไว้)
          3) เฟรม scene ล่าสุดที่กล้อง push มาตอนอ่านป้าย (fallback สุดท้าย)
        """
        ch = channel if channel is not None else self.channel
        try:
            r = requests.get(
                f"{self._base()}/ISAPI/Streaming/channels/{ch}01/picture",
                auth=self._auth(),
                timeout=min(self.timeout, 5),
            )
            if r.status_code == 200 and r.content[:2] == b"\xff\xd8":
                return r.content
        except Exception as e:  # noqa: BLE001
            logger.debug("ISAPI snapshot failed (%s): %s", self.ip, e)

        if self.rtsp_url:
            try:
                from app.services.rtsp_stream import get_frame
                live = get_frame(self.rtsp_url)
                if live:
                    return live
            except Exception as e:  # noqa: BLE001
                logger.warning("RTSP frame fetch failed (%s) — fallback push frame: %s",
                               self.ip, e)

        frame = get_last_frame(self.ip)
        if frame:
            return frame
        raise RuntimeError(
            "ดึงภาพจากกล้องไม่ได้ — เช็ค ISAPI (user/pass ถูกไหม), RTSP, "
            "หรือรอ push ครั้งแรกจากกล้อง"
        )

    # ----------------------------------------------------------------
    # 2. ควบคุมไม้กั้น — ยิง ISAPI /ISAPI/ITC/Entrance/barrierGateCtrl ตรง ๆ (endpoint
    #    ทางการของกล้อง ANPR ตระกูลนี้) ไม่มี field แบบ OpenStrobe ให้ฝังใน push ack แบบ Dahua
    # ----------------------------------------------------------------
    def control_barrier(self, operation: str, barrier_gate_num: int = 1) -> bool:
        """สั่งไม้กั้น Hikvision ผ่าน ISAPI barrierGateCtrl (on/off/stop/locked ตรงตาม
        BarrierControl.operation อยู่แล้ว) — ถ้า endpoint นี้ตอบไม่ได้และเป็นคำสั่งเปิด จะลอง
        fallback (IO output trigger / AccessControl door) เผื่อเฟิร์มแวร์บางรุ่นต่างไป
        แล้วจำ candidate ที่ใช้ได้ไว้ต่อกล้อง ไม่ต้องไล่ใหม่ทุกครั้ง
        """
        primary = ("/ISAPI/ITC/Entrance/barrierGateCtrl",
                   _barrier_gate_ctrl_xml(barrier_gate_num, operation))
        candidates = [primary]
        if operation == "on":
            candidates += _open_fallback_candidates(self.channel, barrier_gate_num)

        cache_key = f"{self.ip}:{self.port}"
        with _cgi_lock:
            cached = _cgi_ok_cache.get(cache_key)
        order = ([cached] if cached in candidates else []) + [c for c in candidates if c != cached]

        last_err = None
        for path, body in order:
            url = f"{self._base()}{path}"
            try:
                r = requests.put(
                    url, data=body, auth=self._auth(),
                    headers={"Content-Type": "application/xml"},
                    timeout=self.timeout,
                )
                if r.status_code < 400:
                    with _cgi_lock:
                        _cgi_ok_cache[cache_key] = (path, body)
                    logger.info("Hikvision barrier '%s' OK via %s (%s)", operation, url, self.ip)
                    return True
                last_err = f"HTTP {r.status_code}: {r.text[:200]}"
            except Exception as e:  # noqa: BLE001
                last_err = str(e)

        raise RuntimeError(
            f"สั่งไม้กั้น '{operation}' ไม่สำเร็จ ({self.ip} gate {barrier_gate_num}) — "
            f"ลองครบ {len(order)} คำสั่งแล้ว ({last_err})"
        )

    # ----------------------------------------------------------------
    # 3. ตรวจสอบว่ากล้อง online ไหม
    # ----------------------------------------------------------------
    def ping(self) -> bool:
        """online ถ้าเรียก ISAPI เบา ๆ ได้ (pull ได้จริง = ยืนยัน user/pass ด้วย) ไม่งั้นดู
        recent push หรือลอง TCP connect เป็นลำดับสุดท้าย
        """
        try:
            r = requests.get(
                f"{self._base()}/ISAPI/System/deviceInfo",
                auth=self._auth(),
                timeout=min(self.timeout, 3),
            )
            if r.status_code == 200:
                return True
        except Exception:  # noqa: BLE001
            pass
        if _recently_seen(self.ip):
            return True
        try:
            with socket.create_connection((self.ip, self.port), timeout=min(self.timeout, 3)):
                return True
        except OSError:
            return False

    def diagnose(self) -> dict:
        """ตรวจสถานะกล้องแบบละเอียด + บอก "สาเหตุ" ให้คนหน้างานวินิจฉัยได้
        คืน {online, reason, tcp, recently_seen, ip, port}
        """
        isapi_ok = False
        isapi_err = None
        try:
            r = requests.get(
                f"{self._base()}/ISAPI/System/deviceInfo",
                auth=self._auth(),
                timeout=min(self.timeout, 3),
            )
            isapi_ok = r.status_code == 200
            if not isapi_ok:
                isapi_err = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            isapi_err = type(e).__name__

        seen = _recently_seen(self.ip)
        tcp_ok = False
        if not isapi_ok:
            try:
                with socket.create_connection((self.ip, self.port), timeout=min(self.timeout, 3)):
                    tcp_ok = True
            except OSError:
                tcp_ok = False

        online = isapi_ok or seen or tcp_ok
        if isapi_ok:
            reason = "✅ เรียก ISAPI กล้องได้ (ออนไลน์ และ user/pass ถูกต้อง)"
        elif seen:
            reason = "✅ กล้อง push เข้ามาเมื่อเร็ว ๆ นี้ (ออนไลน์) — แต่เรียก ISAPI ไม่ได้ (เช็ค user/pass)"
        elif tcp_ok:
            reason = f"⚠️ ต่อ {self.ip}:{self.port} ได้ แต่ ISAPI ตอบผิดพลาด ({isapi_err}) — เช็ค user/pass"
        else:
            reason = (f"❌ ต่อ {self.ip}:{self.port} ไม่ได้ ({isapi_err}) — "
                      "เช็ค IP/สาย LAN/กล้องเปิดอยู่ไหม/อยู่วงเดียวกันไหม")
        return {"online": online, "reason": reason, "tcp": tcp_ok or isapi_ok,
                "recently_seen": seen, "ip": self.ip, "port": self.port}
