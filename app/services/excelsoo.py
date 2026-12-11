"""
Excelsoo X83E LPR Client (HTTP POST "Mode 5")
=============================================
Client สำหรับกล้องอ่านป้าย Excelsoo X83E (EXTC720A) — protocol "Open API Mode 5"
(Excelsoo Open API Specifications For X83E LPR Camera, HTTP POST Mode 5, Ver1.5)

ต่างจาก Dahua/Hikvision อย่างสำคัญ: กล้อง Excelsoo เป็น "push" ล้วน ๆ และ
"การสั่งเปิดไม้กั้น/จอ LED/เสียง ทำผ่าน *เนื้อหา response* ที่ server ตอบกลับ push
ของกล้องเท่านั้น" — ไม่มี CGI ฝั่ง server ยิงไปสั่งกล้องโดยตรง (ดู manual ข้อ 6.3):

  - กล้อง POST (application/x-www-form-urlencoded) มาที่ post_path เดียว ทุก event
    แยกชนิดด้วยฟิลด์ type=online|offline|heartbeat|ioinput  -> app/routers/excelsoo_push.py
  - server ตอบ JSON: {"error_num":0,"error_str":"noerror", ...}
    เปิดไม้กั้น = ใส่ "gpio_data":[{"ionum":"io1","action":"on"}] ใน response นั้น

เพื่อ "ไม่ต้องแก้โครงสร้าง" public API (get_snapshot / control_barrier / ping) จึงมี
signature เหมือน DahuaClient เดิมทุกประการ — แต่ control_barrier() ไม่ยิงออกไปหากล้อง
มันจะ "ฝาก" คำสั่งเปิดไว้ให้ตัว push handler เอาไปแปะใน response รอบถัดไปแทน:

  - ถ้าถูกเรียก *ระหว่าง* กำลังประมวลผล push อยู่ (เช่น auto-open ใน anpr_listener
    ._dispatch) -> เขียนลง contextvar ของ request นั้น -> handler แปะ gpio_data ทันที
  - ถ้าถูกเรียก *นอก* push (เช่น ปุ่มเปิดไม้กั้น manual / cashier ขาออก) -> คิวไว้ใน
    pending-open registry ต่อ IP -> push/heartbeat รอบถัดไปของกล้องนั้นจะ flush ออก
    (อาจดีเลย์ได้ถึง 1 heartbeat — เป็นข้อจำกัดของ protocol push-only)

อ้างอิง: Excelsoo Open API Specifications For X83E LPR Camera — HTTP POST Mode 5 Ver1.5
"""
from __future__ import annotations

import contextvars
import logging
import socket
import threading
import time

logger = logging.getLogger(__name__)


# ====================================================================
# Coordination state (shared กับ app/routers/excelsoo_push.py)
# --------------------------------------------------------------------
# กล้อง push-only คุมไม้กั้นผ่าน response เท่านั้น จึงต้องมี "สะพาน" เล็ก ๆ
# ระหว่าง control_barrier() (ฝั่งสั่ง) กับ push handler (ฝั่งตอบกล้อง)
# ====================================================================

# 1) contextvar: ถูกเซ็ตโดย push handler รอบหนึ่ง ๆ — เก็บ "ผลลัพธ์ที่จะตอบกลับ"
#    ของ request ที่กำลังทำงานอยู่ ถ้า control_barrier ถูกเรียกใน request เดียวกัน
#    (เช่น auto-open) จะเขียนลง holder นี้ แล้ว handler อ่านไปสร้าง gpio_data
_active_response: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "excelsoo_active_response", default=None
)

# 2) pending-open: คิวคำสั่งเปิดไม้กั้นที่มาจากนอก push (manual/cashier) ต่อ IP กล้อง
#    push/heartbeat รอบถัดไปจาก IP นั้นจะหยิบไปแปะ response แล้วเคลียร์
_pending_lock = threading.Lock()
_pending_open: dict[str, dict] = {}        # ip -> {"gate": int, "ts": float}
_PENDING_TTL = 30.0                          # วินาที — คำสั่งเปิดที่ค้างเกินนี้ถือว่าหมดอายุ

# 3) online tracking + last frame: ใช้แทน ping()/snapshot ของกล้องที่ไม่มี CGI
_seen_lock = threading.Lock()
_last_seen: dict[str, float] = {}            # ip -> monotonic ของ push ล่าสุด
_last_frame: dict[str, bytes] = {}           # ip -> panorama JPEG ล่าสุดที่ push มา
_ONLINE_WINDOW = 90.0                         # วินาที — เห็น push ภายในนี้ = online

# 4) soft-trigger (สั่งกล้องถ่ายตามต้องการ) — manual ข้อ 6.7: ตอบ push ด้วย
#    triger_data:{"action":"on"} แล้วกล้องจะถ่าย+อ่านป้ายแล้ว push ผลกลับมา
#    ใช้กับเลนมอเตอร์ไซค์: แตะบัตร ZKTeco CR20E -> request_soft_trigger(ip, ctx)
#    ctx เก็บข้อมูลบัตร/สมาชิกไว้รอ "ผลถ่าย" รอบถัดไปมาตรวจว่าทะเบียนตรงสมาชิกไหม
_trigger_lock = threading.Lock()
_trigger_ctx: dict[str, dict] = {}           # ip -> {card_no, member_id, plates, ..., armed, ts}
_TRIGGER_TTL = 20.0                           # วินาที — รอผลถ่ายไม่เกินนี้ ไม่งั้นทิ้ง ctx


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


def queue_pending_open(ip: str, gate: int = 1) -> None:
    """ฝากคำสั่งเปิดไม้กั้นไว้ให้ push รอบถัดไปของ IP นี้ (มาจาก manual/cashier)"""
    with _pending_lock:
        _pending_open[ip] = {"gate": gate, "ts": time.monotonic()}


def cancel_pending_open(ip: str) -> None:
    with _pending_lock:
        _pending_open.pop(ip, None)


def pop_pending_open(ip: str | None) -> bool:
    """หยิบ (และเคลียร์) คำสั่งเปิดที่ค้างของ IP นี้ — True ถ้ามีและยังไม่หมดอายุ"""
    if not ip:
        return False
    with _pending_lock:
        item = _pending_open.pop(ip, None)
    if not item:
        return False
    return (time.monotonic() - item["ts"]) <= _PENDING_TTL


def mark_seen(ip: str | None, frame: bytes | None = None) -> None:
    """push handler เรียกทุกครั้งที่รับ push — อัปเดต online + เก็บภาพ panorama ล่าสุด"""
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


# ---- soft-trigger (สั่งถ่าย) + card context ----
def request_soft_trigger(ip: str, context: dict | None = None) -> None:
    """ตั้งคำขอให้กล้อง IP นี้ถ่าย 1 ครั้ง (จะถูกส่งใน response push รอบถัดไป)
    context = ข้อมูลบัตร/สมาชิกที่แตะมา (card_no, member_id, member_name, plates[])
    ถ้าซ้อนคำขอเดิม -> ทับ (ใช้บัตรล่าสุด)
    """
    ctx = dict(context or {})
    ctx["armed"] = False
    ctx["ts"] = time.monotonic()
    with _trigger_lock:
        _trigger_ctx[ip] = ctx


def arm_soft_trigger(ip: str | None) -> bool:
    """push handler เรียกตอนรับ push 'idle' (heartbeat/io): ถ้ามีคำขอถ่ายที่ยังไม่ถูกส่ง
    และยังไม่หมดอายุ -> mark armed แล้วคืน True (ให้แปะ triger_data:on ใน response)
    """
    if not ip:
        return False
    with _trigger_lock:
        ctx = _trigger_ctx.get(ip)
        if not ctx:
            return False
        if time.monotonic() - ctx["ts"] > _TRIGGER_TTL:
            _trigger_ctx.pop(ip, None)
            return False
        if ctx["armed"]:
            return False          # ส่งไปแล้ว กำลังรอผลถ่าย — อย่าส่งซ้ำ
        ctx["armed"] = True
        return True


def consume_soft_trigger(ip: str | None) -> dict | None:
    """push handler เรียกตอนได้ "ผลอ่านป้าย": ถ้ามี ctx ของ IP นี้ (= ถ่ายเพราะแตะบัตร)
    -> คืน ctx แล้วเคลียร์ทิ้ง (ผลถ่ายถูกบริโภคแล้ว) ; None = ไม่ใช่ผลจากการแตะบัตร
    """
    if not ip:
        return None
    with _trigger_lock:
        ctx = _trigger_ctx.pop(ip, None)
    if not ctx:
        return None
    if time.monotonic() - ctx["ts"] > _TRIGGER_TTL:
        return None
    return ctx


# ====================================================================
class ExcelsooClient:
    """Excelsoo X83E client — public API ตรงกับ DahuaClient เดิม

    หมายเหตุ: กล้องนี้ push-only จึง "ไม่มี" CGI สำหรับ snapshot/เปิดไม้กั้นโดยตรง
    เมธอดเหล่านี้จึงทำงานผ่านสะพาน push (ดู coordination state ด้านบน)
    """

    def __init__(self, ip: str, port: int, username: str = "admin",
                 password: str = "", timeout: int = 10, rtsp_url: str | None = None):
        self.ip = ip
        self.port = port
        self.username = username
        self.password = password
        self.timeout = timeout
        self.rtsp_url = rtsp_url

    # ----------------------------------------------------------------
    # 1. Snapshot — คืนภาพ panorama ล่าสุดที่กล้อง push มา (ไม่มี pull CGI)
    # ----------------------------------------------------------------
    def get_snapshot(self, channel: int = 1) -> bytes:
        """คืน JPEG ภาพสด:
          1) ถ้าตั้ง rtsp_url ไว้ -> ดึงเฟรมสดจาก RTSP (background grabber)
          2) ไม่งั้น/ยังต่อ RTSP ไม่ได้ -> ใช้เฟรมล่าสุดที่กล้อง push มา
        """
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
        if self.rtsp_url:
            raise RuntimeError(
                "ต่อ RTSP ไม่ได้/ยังไม่มีเฟรม — เช็ค rtsp_url, OpenCV ติดตั้งไหม, "
                "กล้องเปิด RTSP ไหม (ดู log: RTSP grabber)"
            )
        raise RuntimeError(
            "ยังไม่มีภาพจากกล้อง (กล้อง push ภาพมาเฉพาะตอนอ่านป้าย — หรือยังไม่ได้ตั้ง RTSP)"
        )

    # ----------------------------------------------------------------
    # 2. ควบคุมไม้กั้น — ผ่าน response ของ push (ดู docstring ไฟล์)
    # ----------------------------------------------------------------
    def control_barrier(self, operation: str, barrier_gate_num: int = 1) -> bool:
        """สั่งไม้กั้น Excelsoo X83E

        เปิดไม้กั้นจริง ๆ เกิดในฝั่ง push handler (แปะ gpio_data io1=on ใน response)
        เมธอดนี้แค่ "บันทึกเจตนา":
          - ถ้าอยู่ระหว่าง push (auto-open) -> เขียนลง active response ทันที
          - ถ้าไม่ใช่ (manual/cashier)      -> คิวไว้ flush รอบ push ถัดไปของ IP นี้
        operation: 'on'/อื่น ๆ = เปิด, 'off' = ยกเลิก/ปิด
        """
        want_open = operation != "off"

        holder = _active_response.get()
        if holder is not None:
            # อยู่ใน push request เดียวกัน — ตอบกลับกล้องได้เลยในรอบนี้
            holder["open"] = want_open
            holder["gate"] = barrier_gate_num
            logger.info("Excelsoo barrier '%s' (in-push) for %s -> gpio io1=%s",
                        operation, self.ip, "on" if want_open else "off")
            return True

        # นอก push — ฝากไว้ให้ push/heartbeat รอบถัดไปของกล้องนี้หยิบไปเปิด
        if want_open:
            queue_pending_open(self.ip, barrier_gate_num)
            logger.info("Excelsoo barrier 'on' queued for %s (flush on next push)", self.ip)
        else:
            cancel_pending_open(self.ip)
            logger.info("Excelsoo barrier 'off' — cleared pending open for %s", self.ip)
        return True

    # ----------------------------------------------------------------
    # 3. ตรวจสอบว่ากล้อง online ไหม
    # ----------------------------------------------------------------
    def ping(self) -> bool:
        """online ถ้าเพิ่งรับ push/heartbeat ภายใน window — ไม่งั้นลอง TCP connect
        ไปยังพอร์ตเว็บของกล้อง (กล้องนี้ไม่มี CGI ตรวจสถานะให้เรียก)
        """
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
        seen = _recently_seen(self.ip)
        tcp_ok = False
        tcp_err = None
        try:
            with socket.create_connection((self.ip, self.port), timeout=min(self.timeout, 3)):
                tcp_ok = True
        except OSError as e:
            tcp_err = type(e).__name__   # ConnectionRefusedError / TimeoutError / OSError

        online = seen or tcp_ok
        if seen:
            reason = "✅ กล้อง push เข้ามาเมื่อเร็ว ๆ นี้ (ออนไลน์)"
        elif tcp_ok:
            reason = (f"✅ ต่อ {self.ip}:{self.port} ได้ (ออนไลน์) — "
                      "รอกล้อง push event เข้ามาเพื่อให้เห็นภาพ")
        elif tcp_err == "ConnectionRefusedError":
            reason = (f"❌ {self.ip}:{self.port} ปฏิเสธการเชื่อมต่อ — "
                      "เครื่องตอบแต่พอร์ตนี้ไม่เปิด (เช็คว่าพอร์ตถูกไหม)")
        elif tcp_err in ("TimeoutError", "timeout"):
            reason = (f"❌ ต่อ {self.ip}:{self.port} ไม่ได้ (timeout) — "
                      "ไม่มีอุปกรณ์ตอบที่ IP นี้ (เช็ค IP/สาย LAN/กล้องเปิดอยู่ไหม/อยู่วงเดียวกันไหม)")
        else:
            reason = (f"❌ ต่อ {self.ip}:{self.port} ไม่ได้ ({tcp_err}) "
                      "และยังไม่เคยมี push — เช็ค IP/พอร์ต/เครือข่าย")
        return {"online": online, "reason": reason, "tcp": tcp_ok,
                "recently_seen": seen, "ip": self.ip, "port": self.port}
