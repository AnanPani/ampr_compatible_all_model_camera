"""
Dahua ITC ANPR Camera Client
============================
Client สำหรับกล้องอ่านป้าย Dahua ITC (ตระกูล ITC4xx/ITC2xx บอร์ดไม้กั้น) — protocol
"Dahua ITS Integration Protocol (ITSAPI)" V1.22

ต่างจาก Excelsoo X83E เดิมตรงที่:
  1) Push เป็น JSON body (ไม่ใช่ form-urlencoded) ไปที่ "URI คงที่ตามสเปก" เสมอ
     (ดู app/routers/dahua_push.py): /NotificationInfo/TollgateInfo ฯลฯ — ไม่ต้องตั้ง
     "Path" เองในหน้ากล้องแบบ Excelsoo Mode 5
  2) "เปิดไม้กั้น" ตอน auto-open (รถอ่านป้ายผ่าน allow-list) ทำผ่าน field
     "OpenStrobe":true ใน JSON reply ของ push รอบนั้นเลย (สเปกหน้า 11-12: Definition of
     checkpoint ANPR reply response) — แนวคิดเดียวกับ gpio_data ของ Excelsoo แต่เป็น field
     มาตรฐานของสเปกนี้โดยตรง ไม่ต้องยิง CGI แยก
  3) กล้องรุ่นนี้ "pull ได้จริง" ผ่าน Dahua General CGI (คนละสเปกกับ ITSAPI แต่เป็น CGI
     มาตรฐานของกล้อง Dahua ทุกรุ่น) — ต่างจาก Excelsoo ที่เป็น push-only ล้วน ๆ:
       - snapshot.cgi  -> ดึงภาพสดตรง ๆ (ใช้กับ live view กล้อง 4 ตัวหน้าแรก โดยไม่ต้องรอ
         push/RTSP)
       - trafficSnap.cgi / accessControl.cgi / configManager.cgi (AlarmOut) /
         coaxialControlIO.cgi -> เปิดไม้กั้นทันทีตอน "นอก push" (ปุ่ม manual/cashier/
         แตะบัตร) — ลองเรียงตามลำดับ (ดู probe_barrier.py ที่เคยทดสอบกับ DHI-ITC413-PW4D
         จริง) แล้วจำตัวที่ใช้ได้ไว้ต่อกล้อง ไม่ต้องรอ heartbeat รอบถัดไป (heartbeat ของ
         สเปกนี้ค่าแนะนำ 5 นาที — ช้าเกินไปสำหรับกดปุ่ม manual)

อ้างอิง: Dahua ITS Integration Protocol (ITSAPI) V1.22 — บทที่ 5.1-5.3, หน้า 11-12
(Definition of checkpoint ANPR reply response, field "OpenStrobe")
"""
from __future__ import annotations

import contextvars
import logging
import socket
import threading
import time

import requests
from requests.auth import HTTPDigestAuth

logger = logging.getLogger(__name__)


# ====================================================================
# Push coordination (ใช้ร่วมกับ app/routers/dahua_push.py)
# --------------------------------------------------------------------
# auto-open เกิดขึ้น "ระหว่าง" ประมวลผล push (ใน dispatch_event) — ต้องมีสะพานให้
# control_barrier() เขียนผลเปิด/ไม่เปิดไว้ ให้ push handler เอาไปแปะ "OpenStrobe" ใน
# JSON reply ของ request เดียวกัน
# ====================================================================
_active_response: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "dahua_its_active_response", default=None
)

# online tracking + last frame (fallback เวลา pull สดไม่ได้ เช่น network ช่วงสั้น ๆ)
_seen_lock = threading.Lock()
_last_seen: dict[str, float] = {}        # ip -> monotonic ของ push ล่าสุด
_last_frame: dict[str, bytes] = {}       # ip -> ภาพ scene ล่าสุดที่กล้อง push มาตอนอ่านป้าย
_ONLINE_WINDOW = 60.0                     # วินาที — เห็น push ภายในนี้ = online (เสริม ping() ที่ pull ได้จริงอยู่แล้ว)


def begin_response_scope() -> tuple[dict, object]:
    """push handler เรียกตอนเริ่ม request: คืน (holder, token)
    holder = {"open": bool, "gate": int} ให้ control_barrier เขียนผลลง
    อย่าลืม end_response_scope(token) ใน finally
    """
    holder = {"open": False, "gate": 1}
    token = _active_response.set(holder)
    return holder, token


def end_response_scope(token) -> None:
    _active_response.reset(token)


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
# CGI candidates สำหรับเปิดไม้กั้น "นอก push" (ปุ่ม manual/cashier/แตะบัตร)
# เรียงจากคำสั่งที่ ITC ตระกูลไม้กั้นมักใช้มากสุดไปน้อย (ทดสอบไว้ใน probe_barrier.py กับ
# DHI-ITC413-PW4D จริง) — เจอคำสั่งไหนใช้ได้ (HTTP < 400) จะจำไว้ต่อกล้อง ไม่ต้องไล่ใหม่ทุกครั้ง
# ====================================================================
BARRIER_CGI_CANDIDATES = [
    # ตรงตามสเปก Dahua HTTP API 10.4.1 "Open Strobe" เป๊ะ — ใช้ dot notation "info.xxx"
    # ไม่ใช่ array index "info[0].xxx" (ของเดิมผิดรูปแบบ พารามิเตอร์เลยไม่ถูกต้อง กล้องปฏิเสธ
    # เงียบๆ แล้วโค้ดไหลไปเจอ candidate ท้ายๆ ที่ "สำเร็จ" แต่ไม่ใช่กลไกเปิดไม้กั้นจริง)
    # info.plateNumber เป็น field บังคับ (R) ตามสเปก แม้เป็นการเปิดแบบ manual ก็ต้องใส่
    "/cgi-bin/trafficSnap.cgi?action=openStrobe&channel={ch}&info.openType=Normal&info.plateNumber=MANUAL",
    "/cgi-bin/trafficSnap.cgi?action=openStrobe&channel=0&info.openType=Normal&info.plateNumber=MANUAL",
    "/cgi-bin/accessControl.cgi?action=openDoor&channel={ch}&UserID=101&Type=Remote",
    "/cgi-bin/accessControl.cgi?action=openDoor&channel=1",
    "/cgi-bin/coaxialControlIO.cgi?action=control&channel={ch}&info[0].Type=1&info[0].IO=1",
    # หมายเหตุ: ตัดตัว configManager.cgi?action=setConfig&AlarmOut[0].Mode=1 ออกแล้ว —
    # ไม่ใช่กลไกเปิดไม้กั้นจริง เป็นการ "ตั้งค่า" ให้ output นั้นเป็น Always-Open ถาวร
    # (ไม่ใช่ pulse เปิดครั้งเดียว) แถมข้าม logic ควบคุมของ TrafficStrobe (OrderIP/ControlType
    # ที่ตั้งไว้) ไปเลย — ถ้าถูกเลือกใช้จะทำให้ relay ค้างเปิดหรือควบคุมไม่ได้ตามที่ตั้งใจ
]

_cgi_lock = threading.Lock()
_cgi_ok_cache: dict[str, str] = {}       # "ip:port" -> path template ที่เคยเปิดไม้กั้นสำเร็จ


def raw_get(base_url: str, auth, path_with_query: str, timeout: float):
    """GET โดยคงวงเล็บ [ ] ตรง ๆ ใน query string (กัน requests เข้ารหัสเป็น %5B)"""
    s = requests.Session()
    s.auth = auth
    prepped = s.prepare_request(requests.Request("GET", base_url))
    prepped.url = f"{base_url}{path_with_query}"
    return s.send(prepped, timeout=timeout)


def _cgi_open_strobe(ip: str, port: int, username: str, password: str,
                      channel: int, timeout: float) -> bool:
    """ยิง CGI เปิดไม้กั้นทันที (นอก push) — ลองตัวที่เคยสำเร็จก่อน ไม่งั้นไล่ทั้งลิสต์"""
    base_url = f"http://{ip}:{port}"
    auth = HTTPDigestAuth(username, password)
    cache_key = f"{ip}:{port}"

    with _cgi_lock:
        cached = _cgi_ok_cache.get(cache_key)
    order = ([cached] if cached else []) + [c for c in BARRIER_CGI_CANDIDATES if c != cached]

    last_err = None
    for tmpl in order:
        path = tmpl.format(ch=channel)
        try:
            r = raw_get(base_url, auth, path, timeout)
            if r.status_code < 400:
                with _cgi_lock:
                    _cgi_ok_cache[cache_key] = tmpl
                logger.info("Dahua barrier open OK via %s (%s)", path, ip)
                return True
            last_err = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
    raise RuntimeError(f"เปิดไม้กั้นไม่สำเร็จ — ลองครบ {len(order)} คำสั่งแล้ว ({last_err})")


# ====================================================================
class DahuaITSClient:
    """Dahua ITC client — public API ตรงกับ ExcelsooClient เดิมทุกประการ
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

    # ----------------------------------------------------------------
    # 1. Snapshot — pull ตรงจากกล้องก่อน (สดสุด) แล้วค่อย fallback
    # ----------------------------------------------------------------
    def get_snapshot(self, channel: int | None = None) -> bytes:
        """คืน JPEG ภาพสด:
          1) Dahua snapshot.cgi (pull ตรง — กล้องรุ่นนี้ทำได้จริง ต่างจาก Excelsoo)
          2) RTSP (ถ้าตั้ง rtsp_url ไว้)
          3) เฟรม panorama ล่าสุดที่กล้อง push มาตอนอ่านป้าย (fallback สุดท้าย)
        """
        ch = channel if channel is not None else self.channel
        try:
            r = requests.get(
                f"http://{self.ip}:{self.port}/cgi-bin/snapshot.cgi",
                params={"channel": ch},
                auth=HTTPDigestAuth(self.username, self.password),
                timeout=min(self.timeout, 5),
            )
            if r.status_code == 200 and r.content[:2] == b"\xff\xd8":
                return r.content
        except Exception as e:  # noqa: BLE001
            logger.debug("snapshot.cgi failed (%s): %s", self.ip, e)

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
            "ดึงภาพจากกล้องไม่ได้ — เช็ค snapshot.cgi (user/pass ถูกไหม), RTSP, "
            "หรือรอ push ครั้งแรกจากกล้อง"
        )

    # ----------------------------------------------------------------
    # 2. ควบคุมไม้กั้น
    # ----------------------------------------------------------------
    def control_barrier(self, operation: str, barrier_gate_num: int = 1) -> bool:
        """สั่งไม้กั้น Dahua ITC

          - ระหว่าง push (auto-open ใน dispatch_event) -> เขียนลง active response ให้ push
            handler แปะ "OpenStrobe":true ใน JSON reply รอบนั้นด้วย (สเปกหน้า 11-12) *และ*
            ยิง CGI trafficSnap.cgi?action=openStrobe ตรง ๆ ควบคู่กันเสมอ — กันกรณีเฟิร์มแวร์รุ่นนี้
            ไม่ได้ implement การเปิดผ่าน reply field จริง (branch ทดสอบก่อนหน้าเปิดผ่าน CGI ตรง
            ล้วน ๆ แล้วใช้งานได้จริง จึงยึดวิธีนี้เป็นหลัก ไม่ใช่พึ่ง reply field อย่างเดียว)
          - นอก push (ปุ่ม manual/cashier/แตะบัตร) -> ยิง CGI เปิดไม้กั้นทันที ไม่รอ heartbeat
            (heartbeat ของสเปกนี้ default 5 นาที — ช้าเกินไปสำหรับกดปุ่ม)
        operation: 'on'/อื่น ๆ = เปิด, 'off' = ไม่เปิด/ยกเลิก
        """
        want_open = operation != "off"

        holder = _active_response.get()
        if holder is not None:
            holder["open"] = want_open
            holder["gate"] = barrier_gate_num
            logger.info("Dahua barrier '%s' (in-push) for %s -> OpenStrobe=%s (+ CGI)",
                        operation, self.ip, want_open)

        if not want_open:
            logger.info("Dahua barrier '%s' — relay เปิดไม้กั้นเป็นแบบ pulse (ไม้กั้นปิดเอง "
                        "หลังรถผ่าน loop detector) ไม่มีคำสั่งปิด/หยุดแยก — ข้าม", operation)
            return True

        # หมายเหตุ: raise ต่อเสมอถ้า CGI ล้มเหลว (ทั้ง in-push และ manual) — "OpenStrobe" reply
        # field ถูกเซ็ตไว้ใน holder ไปแล้วก่อนหน้านี้ ไม่ได้หายไปถ้า exception นี้ raise ต่อ
        # (dahua_push.py อ่านจาก holder ไม่ได้ขึ้นกับว่าเมธอดนี้ raise หรือไม่) แต่ผู้เรียก
        # (anpr_listener._dispatch / cameras.py barrier endpoint) ต้อง "เห็น" ว่าเปิดไม่สำเร็จจริง
        # เพื่อบันทึก gate_opened=False และแจ้ง error — ห้าม swallow ตรงนี้เด็ดขาด
        return _cgi_open_strobe(self.ip, self.port, self.username, self.password,
                                 barrier_gate_num, self.timeout)

    # ----------------------------------------------------------------
    # 3. ตรวจสอบว่ากล้อง online ไหม
    # ----------------------------------------------------------------
    def ping(self) -> bool:
        """online ถ้าเรียก CGI เบา ๆ ได้ (pull ได้จริง = ยืนยัน user/pass ด้วย) ไม่งั้นดู
        recent push หรือลอง TCP connect เป็นลำดับสุดท้าย
        """
        try:
            r = requests.get(
                f"http://{self.ip}:{self.port}/cgi-bin/magicBox.cgi",
                params={"action": "getDeviceType"},
                auth=HTTPDigestAuth(self.username, self.password),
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
        cgi_ok = False
        cgi_err = None
        try:
            r = requests.get(
                f"http://{self.ip}:{self.port}/cgi-bin/magicBox.cgi",
                params={"action": "getDeviceType"},
                auth=HTTPDigestAuth(self.username, self.password),
                timeout=min(self.timeout, 3),
            )
            cgi_ok = r.status_code == 200
            if not cgi_ok:
                cgi_err = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            cgi_err = type(e).__name__

        seen = _recently_seen(self.ip)
        tcp_ok = False
        if not cgi_ok:
            try:
                with socket.create_connection((self.ip, self.port), timeout=min(self.timeout, 3)):
                    tcp_ok = True
            except OSError:
                tcp_ok = False

        online = cgi_ok or seen or tcp_ok
        if cgi_ok:
            reason = "✅ เรียก CGI กล้องได้ (ออนไลน์ และ user/pass ถูกต้อง)"
        elif seen:
            reason = "✅ กล้อง push เข้ามาเมื่อเร็ว ๆ นี้ (ออนไลน์) — แต่เรียก CGI ไม่ได้ (เช็ค user/pass)"
        elif tcp_ok:
            reason = f"⚠️ ต่อ {self.ip}:{self.port} ได้ แต่ CGI ตอบผิดพลาด ({cgi_err}) — เช็ค user/pass"
        else:
            reason = (f"❌ ต่อ {self.ip}:{self.port} ไม่ได้ ({cgi_err}) — "
                      "เช็ค IP/สาย LAN/กล้องเปิดอยู่ไหม/อยู่วงเดียวกันไหม")
        return {"online": online, "reason": reason, "tcp": tcp_ok or cgi_ok,
                "recently_seen": seen, "ip": self.ip, "port": self.port}
