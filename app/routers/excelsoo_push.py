"""
Excelsoo X83E "Mode 5" Push (Webhook) endpoint
==============================================
กล้อง Excelsoo X83E (Open API Mode 5) ตั้งค่าในหน้าเว็บกล้อง:
  Working mode = 5, Server Address/Port/Path = <ip ของ server>:<port>/excelsoo/push
แล้วกล้องจะ POST (application/x-www-form-urlencoded) มาที่ "path เดียว" ทุก event
แยกชนิดด้วยฟิลด์ type:

  type=online | offline -> ผลอ่านป้าย (plate_num, picture, closeup_pic, ...)
  type=heartbeat        -> heartbeat (ต้องตอบ error_num:0 ไม่งั้นกล้องเข้าสถานะ offline)
  type=ioinput          -> IO event (loop/ปุ่ม ฯลฯ)

การเปิดไม้กั้น = แปะ JSON ใน "response" ของ push นี้ (manual ข้อ 6.3):
  {"error_num":0,"error_str":"noerror","gpio_data":[{"ionum":"io1","action":"on"}]}

map push -> กล้อง โดยอิง source IP ของ request เทียบ CameraConfig.ip (เหมือน dahua เดิม)
และ flush คำสั่งเปิดไม้กั้นที่ค้างจาก manual/cashier (ดู app/services/excelsoo.py)

อ้างอิง: Excelsoo Open API Specifications For X83E LPR Camera — HTTP POST Mode 5 Ver1.5
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import json as _json
import logging
import threading
import time
from datetime import datetime
from urllib.parse import parse_qsl

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.database import SessionLocal
from app.models import CameraConfig, SystemSetting
from app.services import camera_vendor
from app.services.anpr_listener import dispatch_event
from app.services.excelsoo import (
    arm_soft_trigger,
    begin_response_scope,
    consume_soft_trigger,
    end_response_scope,
    mark_seen,
    pop_pending_open,
)
from app.services.excelsoo_trust_list import pop_pending_whitelist

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/excelsoo", tags=["excelsoo-mode5"])


# ============================================================
# Duplicate-plate filter — กันกล้องยิงป้ายเดิมซ้ำถี่ ๆ (ดู Settings → ANPR)
# (ใช้ค่าเดียวกับเดิม: SystemSetting key 'dup_filter_seconds')
# ============================================================
_DUP_DEFAULT = 30
_dup_lock = threading.Lock()
_recent_plates: dict[tuple[str, str], float] = {}
_dup_window_cache = {"val": None, "ts": 0.0}


def _dup_window_seconds() -> int:
    now = time.monotonic()
    if _dup_window_cache["val"] is None or now - _dup_window_cache["ts"] > 10:
        val = _DUP_DEFAULT
        try:
            with SessionLocal() as db:
                row = (
                    db.query(SystemSetting)
                    .filter(SystemSetting.key == "dup_filter_seconds")
                    .first()
                )
                if row and row.value not in (None, ""):
                    val = int(row.value)
        except Exception:
            val = _DUP_DEFAULT
        _dup_window_cache["val"] = max(0, val)
        _dup_window_cache["ts"] = now
    return _dup_window_cache["val"]


def _is_duplicate(camera_key: str, plate: str) -> tuple[bool, int]:
    window = _dup_window_seconds()
    if window <= 0:
        return False, 0
    key = (camera_key, plate)
    now = time.monotonic()
    with _dup_lock:
        last = _recent_plates.get(key)
        if last is not None and (now - last) < window:
            return True, window
        _recent_plates[key] = now
        if len(_recent_plates) > 500:
            cutoff = now - max(window, 300)
            for k in [k for k, t in _recent_plates.items() if t < cutoff]:
                _recent_plates.pop(k, None)
    return False, window


# ============================================================
# Same-camera cooldown — กัน "รถคันเดียวถูกอ่านซ้ำ" ตอนไม้กั้นบัง/รถจอดค้าง
# แล้วอ่านเพี้ยนเป็น "คนละทะเบียน" (dup filter ต่อป้ายจับไม่ได้ เพราะทะเบียนต่างกัน)
# รถผ่านไม้กั้นทีละคัน (รอบละหลายวินาที) → กล้องเดิมยิงผลถี่กว่า N วิ = คันเดิม → ตัดทิ้ง
# ปรับได้ที่ SystemSetting 'camera_min_interval_seconds' (0 = ปิด), default 3 วินาที
# ============================================================
_CAM_INTERVAL_DEFAULT = 3
_cam_lock = threading.Lock()
_cam_recent: dict[str, float] = {}
_cam_interval_cache = {"val": None, "ts": 0.0}


def _cam_interval_seconds() -> int:
    now = time.monotonic()
    if _cam_interval_cache["val"] is None or now - _cam_interval_cache["ts"] > 10:
        val = _CAM_INTERVAL_DEFAULT
        try:
            with SessionLocal() as db:
                row = (
                    db.query(SystemSetting)
                    .filter(SystemSetting.key == "camera_min_interval_seconds")
                    .first()
                )
                if row and row.value not in (None, ""):
                    val = int(row.value)
        except Exception:
            val = _CAM_INTERVAL_DEFAULT
        _cam_interval_cache["val"] = max(0, val)
        _cam_interval_cache["ts"] = now
    return _cam_interval_cache["val"]


def _camera_cooldown(camera_key: str) -> bool:
    """True ถ้ากล้องตัวนี้เพิ่งมีผลอ่านที่ "รับไปแล้ว" ภายในช่วง cooldown (= คันเดิมอ่านซ้ำ)"""
    window = _cam_interval_seconds()
    if window <= 0:
        return False
    now = time.monotonic()
    with _cam_lock:
        last = _cam_recent.get(camera_key)
        if last is not None and (now - last) < window:
            return True                 # ยังอยู่ใน cooldown — คันเดิม (อย่าอัปเดตเวลา)
        _cam_recent[camera_key] = now   # รับคันนี้ → เริ่มนับ cooldown ใหม่
        return False


# ============================================================
# Camera resolution
# ============================================================
def _resolve_camera(client_host: str | None, cam_ip: str | None) -> dict | None:
    """หา camera config: ลอง source IP ก่อน แล้วค่อย cam_ip ในฟิลด์ push
    ถ้าไม่ match แต่มีกล้อง enabled อยู่ตัวเดียว -> ใช้ตัวนั้น (เผื่อ NAT/เทสตัวเดียว)
    """
    with SessionLocal() as db:
        rows = db.query(CameraConfig).all()
        match = None
        for cand in (client_host, cam_ip):
            if not cand:
                continue
            by_ip = [r for r in rows if r.ip == cand]
            match = next((r for r in by_ip if r.enabled), None) or (by_ip[0] if by_ip else None)
            if match:
                break
        if match is None:
            enabled = [r for r in rows if r.enabled]
            if len(enabled) == 1:
                match = enabled[0]
        if match is None:
            return None
        return {
            "key": match.key, "name": match.name, "ip": match.ip, "port": match.port,
            "username": match.username, "password": match.password,
            "model": match.model, "channel": match.channel,
            "barrier_gate_num": match.barrier_gate_num,
            "enabled": match.enabled,
            "auto_open_allowed": match.auto_open_allowed,
        }


# ============================================================
# Field parsing
# ============================================================
# ฟิลด์ภาพ — เผื่อเฟิร์มแวร์ใช้ชื่อไม่ตรงคู่มือเป๊ะ (documented name มาก่อน)
_PICTURE_KEYS = ("picture", "image", "full_pic", "big_pic", "panorama")
_CLOSEUP_KEYS = ("closeup_pic", "close_pic", "plate_pic", "platepic", "closeuppic", "plate_image")


def _pick(fields: dict, keys) -> str:
    """คืนค่าฟิลด์แรกที่ไม่ว่างจากรายชื่อ key (รองรับชื่อฟิลด์ที่ต่างกันตามรุ่น)"""
    for k in keys:
        v = fields.get(k)
        if v:
            return v
    return ""


def _decode_image_b64(s: str) -> bytes:
    """ถอด base64 ของภาพให้ทนทาน — รองรับหลายแบบที่กล้องอาจส่งมา แล้วคืนเฉพาะที่เป็น JPEG จริง:
      A) แบบ Excelsoo mangle (manual 5.1.2): '+'->'-', '/'->'_', '=' -> '.'
      B) base64 มาตรฐานที่ '+' ถูก urldecode กลายเป็น space (เฟิร์มแวร์ที่ไม่ mangle)
      C) base64/urlsafe มาตรฐานตรง ๆ
    ตรวจ magic 0xFFD8 (JPEG) เพื่อยืนยันว่าถอดถูกแบบ ไม่งั้นลองแบบถัดไป
    """
    if not s:
        return b""
    candidates = (
        s.replace("-", "+").replace("_", "/").replace(".", "="),  # A: mangled
        s.replace(" ", "+"),                                        # B: '+'->space ตอน urldecode
        s,                                                          # C: ตรง ๆ
    )
    for cand in candidates:
        cand += "=" * (-len(cand) % 4)   # เติม padding ให้ครบ 4
        try:
            raw = base64.b64decode(cand)
        except (binascii.Error, ValueError):
            continue
        if raw[:2] == b"\xff\xd8":       # JPEG SOI marker
            return raw
    logger.warning("[excelsoo] decode image: ไม่ได้ JPEG (len=%d head=%r) — "
                   "เช็คการเข้ารหัส base64 ของกล้อง", len(s), s[:16])
    return b""


def _norm_confidence(val: str | None) -> int | None:
    """Excelsoo confidence ช่วง 0-28 -> สเกลเป็น % (0-100) ให้เข้ากับ system เดิม"""
    try:
        c = int(val)
    except (TypeError, ValueError):
        return None
    if c <= 0:
        return 0
    pct = round(c / 28 * 100)
    return max(0, min(100, pct))


def _to_iso(start_time: str | None) -> str | None:
    """start_time = วินาที unix (epoch) -> ISO string ให้ dispatch_event ใช้"""
    try:
        return datetime.fromtimestamp(int(start_time)).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _parse_online(fields: dict) -> dict | None:
    """แปลง Mode 5 'online' upload -> internal event dict (เหมือน parse_tollgate_info)"""
    plate = (fields.get("plate_num") or "").strip()
    if not plate:
        return None
    # ตัด base64 ภาพออกจาก raw เพื่อไม่ให้ log/DB บวม (ครอบคลุมชื่อฟิลด์ภาพทุกแบบ)
    _img_keys = set(_PICTURE_KEYS) | set(_CLOSEUP_KEYS)
    raw_min = {k: v for k, v in fields.items() if k not in _img_keys}
    return {
        "event_type": "ANPR",
        "ip_address": fields.get("cam_ip"),
        "date_time": _to_iso(fields.get("start_time")),
        "channel_id": None,
        "license_plate": plate,
        "plate_color": fields.get("plate_color"),
        "direction": fields.get("vdc_type"),     # in / out
        "confidence": _norm_confidence(fields.get("confidence")),
        "lane": None,
        "country": None,
        "raw_xml": _json.dumps(raw_min, ensure_ascii=False)[:20000],
    }


# ============================================================
# Response helpers
# ============================================================
# output ที่จะสั่งตอนเปิดไม้กั้น
# ตามคู่มือ Excelsoo Mode 5 (5.4.3 / 6.3): "io1" คือขาเปิดไม้กั้นตายตัว (fixed for gate open)
# *** ถ้า io1 ไม่ทำงาน ปัญหาอยู่ที่ "การตั้งค่ากล้อง" ไม่ใช่โค้ด: ต้องตั้ง
#     "Opens the entrance gate automatically" = "Control by server" (โหมด 3)
#     กล้องถึงจะเปิดไม้กั้นตาม gpio_data ที่ server ตอบกลับ ***
# ปรับ ionum ได้ผ่าน SystemSetting 'barrier_gpio_ions' เผื่อรุ่นแปลก (ปกติไม่ต้องแตะ)
_DEFAULT_BARRIER_IONS = ["io1"]
_ion_cache = {"val": None, "ts": 0.0}


def _barrier_ions() -> list[str]:
    now = time.monotonic()
    if _ion_cache["val"] is None or now - _ion_cache["ts"] > 10:
        ions = _DEFAULT_BARRIER_IONS
        try:
            with SessionLocal() as db:
                row = (
                    db.query(SystemSetting)
                    .filter(SystemSetting.key == "barrier_gpio_ions")
                    .first()
                )
                if row and row.value:
                    parsed = [s.strip() for s in row.value.split(",") if s.strip()]
                    if parsed:
                        ions = parsed
        except Exception:
            ions = _DEFAULT_BARRIER_IONS
        _ion_cache["val"] = ions
        _ion_cache["ts"] = now
    return _ion_cache["val"]


def _flush_open(ip: str | None) -> bool:
    """หยิบคำสั่งเปิดไม้กั้นที่ค้างไว้ของ IP นี้ แล้วเคารพสวิตช์ "ไม้กั้น" ในหน้า Settings

    ปิดสวิตช์อยู่ = เคลียร์คำสั่งทิ้ง (ไม่ให้ค้างไปเปิดทีหลังตอนเปิดสวิตช์) แล้วคืน False
    """
    if not camera_vendor.barrier_enabled():
        pop_pending_open(ip)
        return False
    return pop_pending_open(ip)


def _resp(open_gate: bool = False, soft_trigger: bool = False,
         whitelist_data: list[dict] | None = None) -> JSONResponse:
    """สร้าง response Mode 5 — error_num:0 = ปกติ
      - open_gate      -> gpio_data (เปิดไม้กั้น/รีเลย์ alarm output; manual 5.4.3)
      - soft_trigger   -> triger_data action=on (สั่งกล้องถ่าย 1 ครั้ง; manual 6.7)
      - whitelist_data -> เพิ่ม/ลบทะเบียนในกล้อง (manual 6.6) — ฝากเฉพาะ response ของ
        heartbeat/ioinput เท่านั้นตามที่ manual แนะนำ (ดู app/services/excelsoo_trust_list.py)
    """
    body: dict = {"error_num": 0, "error_str": "noerror"}
    if open_gate:
        body["gpio_data"] = [{"ionum": ion, "action": "on"} for ion in _barrier_ions()]
    if soft_trigger:
        body["triger_data"] = {"action": "on"}
    if whitelist_data:
        body["whitelist_data"] = whitelist_data
    return JSONResponse(body)


# ============================================================
# Endpoint — รับทุกชนิด push (แยกด้วยฟิลด์ type)
# กล้องตั้ง Path เป็นอะไรก็ได้ -> รับได้ทั้ง /excelsoo/push และ catch-all ทุก path
# (ดู excelsoo_catch_all + การ register ใน app/main.py)
# ============================================================
@router.post("/push")
async def excelsoo_push(request: Request):
    return await process_excelsoo_push(request)


# มาร์กเกอร์ว่า body เป็น Excelsoo Mode 5 จริง (กัน catch-all ไปรับ POST มั่ว ๆ)
_EXCELSOO_MARKERS = ("type", "mode", "plate_num", "cam_id")


async def excelsoo_catch_all(full_path: str, request: Request):
    """รับ push Mode 5 ที่ "path ใดก็ได้" (เผื่อ admin ตั้ง Path ในหน้ากล้องเป็นค่าอื่น เช่น
    / หรือ /postdir /ais ตามตัวอย่างในคู่มือ) — ตรวจว่าเป็น Excelsoo จริงก่อน
    ถ้าไม่ใช่คืน 404 ตามปกติ (ไม่กลืน error ของ path อื่น)

    route นี้ register ท้ายสุดใน main.py จึงจับเฉพาะ POST ที่ไม่ตรง route อื่นเลย
    """
    fields = await _read_form(request)
    if not any(k in fields for k in _EXCELSOO_MARKERS):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    logger.info("[excelsoo] push caught at /%s (camera Path) — type=%s",
                full_path, fields.get("type"))
    return await process_excelsoo_push(request, fields=fields)


async def process_excelsoo_push(request: Request, fields: dict | None = None) -> JSONResponse:
    # ยี่ห้อกล้องที่ระบบเลือกอยู่ (Settings → ยี่ห้อกล้อง) — ถ้าไม่ใช่ Excelsoo ก็ตอบ ack
    # เปล่า ๆ ไม่ประมวลผล (กันกล้องตัวเก่ายิงเข้ามาปนหลังสลับยี่ห้อ) ยังตอบ 200 เพื่อไม่ให้
    # กล้องตกสถานะ offline / retry รัว ๆ
    if camera_vendor.current_vendor() != camera_vendor.VENDOR_EXCELSOO:
        logger.info("[excelsoo] push ignored — ยี่ห้อที่ระบบเลือกอยู่คือ %s",
                    camera_vendor.current_vendor())
        return _resp()

    if fields is None:
        fields = await _read_form(request)
    client_host = _host(request)
    cam_ip = fields.get("cam_ip")
    msg_type = (fields.get("type") or "").strip().lower()

    mark_seen(client_host)
    if cam_ip and cam_ip != client_host:
        mark_seen(cam_ip)
    camera_vendor.note_push(client_host, "/excelsoo/push")

    # ---- heartbeat / ioinput: ack + flush คำสั่งเปิดที่ค้าง + ส่ง soft-trigger/whitelist ที่ค้าง ----
    # (manual 6.6 แนะนำให้ส่งคำสั่งคุมกล้อง "รวมถึง whitelist" ไปกับ response ของ heartbeat)
    if msg_type in ("heartbeat", "ioinput", ""):
        open_gate = _flush_open(client_host) or _flush_open(cam_ip)
        trig = arm_soft_trigger(client_host) or arm_soft_trigger(cam_ip)
        wl = None
        if camera_vendor.trust_list_enabled():
            wl = pop_pending_whitelist(client_host) or pop_pending_whitelist(cam_ip)
        if msg_type != "heartbeat" or trig or wl:
            logger.info("[excelsoo] %s from %s (ack%s%s%s)", msg_type or "?", client_host,
                        ", flush open" if open_gate else "",
                        ", soft-trigger" if trig else "",
                        f", whitelist x{len(wl)}" if wl else "")
        return _resp(open_gate=open_gate, soft_trigger=trig, whitelist_data=wl)

    # ---- online / offline: ผลอ่านป้าย ----
    cfg = _resolve_camera(client_host, cam_ip)
    if not cfg:
        logger.warning("[excelsoo] %s from unknown IP %s/%s — no camera matched",
                       msg_type, client_host, cam_ip)
        return _resp()

    # กล้องตัวนี้มีการติดต่อเข้ามา (ให้หน้า Settings เห็นแม้ IP ต้นทางไม่ตรง config)
    camera_vendor.note_camera(cfg["ip"], "/excelsoo/push")

    event = _parse_online(fields)

    # diagnostic: บอกว่ากล้องส่งฟิลด์อะไรมา + มีภาพรถ/ภาพป้ายไหม (ช่วยไล่ปัญหา "ภาพไม่ขึ้น")
    pic_raw = _pick(fields, _PICTURE_KEYS)
    close_raw = _pick(fields, _CLOSEUP_KEYS)
    logger.info("[%s] %s fields=%s | picture=%dB closeup=%dB",
                cfg["key"], msg_type, sorted(fields.keys()), len(pic_raw), len(close_raw))

    # ผลถ่ายนี้มาจากการ "แตะบัตร" (เลนมอเตอร์ไซค์) ไหม?
    # ถ้าใช่ -> โหมดบัตร: บันทึกภาพ + เปิดไม้กั้นเลย (ไม่ตรวจป้าย เพราะมุมกล้องมอไซค์
    # มักไม่ติดป้าย) ไม้กั้นเปิดจาก pending-open ตั้งแต่ตอนแตะบัตรอยู่แล้ว
    card_ctx = consume_soft_trigger(client_host) or consume_soft_trigger(cam_ip) \
        or consume_soft_trigger(cfg["ip"])
    if card_ctx is not None:
        return _handle_card_capture(cfg, fields, event, card_ctx, client_host)

    # ---- โหมดปกติ (รถยนต์ ANPR): ต้องมีป้าย ----
    if not event:
        logger.info("[%s] %s ignored — no plate_num", cfg["key"], msg_type)
        return _resp(open_gate=_flush_open(cfg["ip"]))

    plate = event["license_plate"]

    # เก็บสถิติ "อ่านทะเบียนได้ล่าสุด" ไว้โชว์ในหน้า Settings (ก่อนตัวกรอง dup/cooldown)
    camera_vendor.note_plate(cfg["ip"], plate)

    # กรองป้ายซ้ำ (รถจอดค้างหน้าไม้กั้น กล้องยิงป้ายเดิมรัว ๆ) — แต่ยัง flush คำสั่งเปิดที่ค้างได้
    is_dup, window = _is_duplicate(cfg["key"], plate)
    if is_dup:
        logger.info("[%s] duplicate plate %s within %ds — skipped", cfg["key"], plate, window)
        return _resp(open_gate=_flush_open(cfg["ip"]))

    # กันรถคันเดิมถูกอ่านซ้ำเป็น "คนละทะเบียน" (ไม้กั้นบัง/อ่านเพี้ยน) — รับคันแรก ตัดที่ตามมาถี่ ๆ
    if _camera_cooldown(cfg["key"]):
        logger.info("[%s] plate %s within camera cooldown — skipped (คันเดิมอ่านซ้ำ)",
                    cfg["key"], plate)
        return _resp(open_gate=_flush_open(cfg["ip"]))

    # เก็บภาพ panorama ไว้ให้ get_snapshot() ใช้ (กล้องไม่มี CGI ดึงภาพสด)
    scene_jpeg = _decode_image_b64(pic_raw)
    plate_jpeg = _decode_image_b64(close_raw)
    if scene_jpeg:
        mark_seen(cfg["ip"], frame=scene_jpeg)

    # เปิด scope ให้ control_barrier (auto-open ใน dispatch) เขียนผลเปิดไม้กั้นลงมาได้
    holder, token = begin_response_scope()
    try:
        loop = asyncio.get_running_loop()
        dispatch_event(cfg["key"], cfg, event, scene_jpeg, loop, plate_jpeg=plate_jpeg)
    finally:
        end_response_scope(token)

    # รวมเจตนาเปิด: auto-open (holder) + คำสั่ง manual/cashier ที่ค้าง (pending)
    open_gate = holder["open"] or _flush_open(cfg["ip"])

    logger.info("[%s] %s plate=%s from %s -> gate=%s",
                cfg["key"], msg_type, plate, client_host, "OPEN" if open_gate else "-")
    return _resp(open_gate=open_gate)


def _handle_card_capture(cfg, fields, event, ctx, client_host) -> JSONResponse:
    """โหมดบัตร (เลนมอเตอร์ไซค์): แตะบัตรสมาชิกถูกต้องแล้ว -> บันทึกภาพ+เหตุการณ์
    และเปิดไม้กั้น โดย "ไม่ตรวจ" ว่าทะเบียนตรงไหม (กล้องมอไซค์มักอ่านป้ายไม่ได้)
    ไม้กั้นถูกสั่งเปิดผ่าน pending-open ตั้งแต่ตอนแตะบัตรแล้ว — ตรงนี้แค่ย้ำ + ลง log
    """
    plates = ctx.get("plates") or []
    member = ctx.get("member_name")
    card_no = ctx.get("card_no")

    if event is None:
        # กล้องอ่านป้ายไม่ได้ -> ใช้ทะเบียนที่ลงทะเบียนไว้ของสมาชิกเป็นตัวแทนใน log
        event = {
            "event_type": "ANPR",
            "ip_address": fields.get("cam_ip"),
            "date_time": _to_iso(fields.get("start_time")),
            "channel_id": None,
            "license_plate": plates[0] if plates else "—",
            "plate_color": None,
            "direction": fields.get("vdc_type"),
            "confidence": None, "lane": None, "country": None,
            "raw_xml": _json.dumps(
                {"card_no": card_no, "member": member, "card_entry": True, "plate_read": False},
                ensure_ascii=False),
        }
    else:
        try:
            raw = _json.loads(event.get("raw_xml") or "{}")
        except (ValueError, TypeError):
            raw = {}
        raw.update({"card_no": card_no, "member": member, "card_entry": True})
        event["raw_xml"] = _json.dumps(raw, ensure_ascii=False)[:20000]

    scene_jpeg = _decode_image_b64(_pick(fields, _PICTURE_KEYS))
    plate_jpeg = _decode_image_b64(_pick(fields, _CLOSEUP_KEYS))
    if scene_jpeg:
        mark_seen(cfg["ip"], frame=scene_jpeg)

    holder, token = begin_response_scope()
    try:
        loop = asyncio.get_running_loop()
        # force_open=True: ย้ำเปิด + บันทึก gate_opened=True (สมาชิกได้รับอนุญาตจากบัตร)
        dispatch_event(cfg["key"], cfg, event, scene_jpeg, loop,
                       plate_jpeg=plate_jpeg, force_open=True)
    finally:
        end_response_scope(token)

    logger.info("[%s] แตะบัตร %s (%s) -> บันทึกภาพ + เปิดไม้กั้น (plate=%s, img=%s)",
                cfg["key"], card_no, member, event["license_plate"],
                "yes" if scene_jpeg else "no")
    return _resp(open_gate=camera_vendor.barrier_enabled())


# ============================================================
async def _read_form(request: Request) -> dict:
    """parse application/x-www-form-urlencoded เป็น dict (ทนทาน: parse จาก raw body
    เพื่อคุม decoding เอง — base64 ภาพถูกแทน '+' ไปแล้วจึงไม่โดน '+'->space)
    """
    try:
        raw = await request.body()
        text = raw.decode("utf-8", errors="replace")
        return dict(parse_qsl(text, keep_blank_values=True))
    except Exception:
        logger.info("[excelsoo] cannot parse body from %s", _host(request))
        return {}


def _host(request: Request) -> str | None:
    return request.client.host if request.client else None
