"""
Dahua ITC "ITSAPI" push (webhook) endpoints
============================================
กล้อง Dahua ITC (ANPR ติดไม้กั้น) POST JSON มาที่ "URI คงที่ตามสเปก" เอง — ต่างจาก
Excelsoo X83E เดิมที่ path ตั้งเองได้ (Mode 5):

  /NotificationInfo/DeviceInfo    -> ข้อมูลอุปกรณ์ (push ครั้งแรก + เมื่อเปลี่ยน)
  /NotificationInfo/KeepAlive     -> heartbeat (ค่าแนะนำสเปก: ทุก 5 นาที)
  /NotificationInfo/TollgateInfo  -> ผลอ่านป้าย + ภาพ — event หลักที่ระบบนี้ใช้
  /NotificationInfo/ParkingInfo, /NotificationInfo/AlarmInfo,
  /NotificationInfo/TrafficViolationInfo, /NotificationInfo/TrafficFluxInfo,
  /NotificationInfo/TimedParkingSpaceInfo -> ack เฉย ๆ (ฟีเจอร์จอดในช่อง/สถิติจราจร/
  ป้ายแดง ที่ระบบลานจอดรถ+ไม้กั้นนี้ไม่ได้ใช้ — ack กันกล้อง retry/alarm เผื่อเปิดใช้มาโดยไม่ตั้งใจ)

ตั้งค่าฝั่งกล้อง (หน้าเว็บกล้อง → Setup/Event → ITC หรือ Network → Center/Platform):
  Server Address = IP เครื่อง server, Port = พอร์ตของระบบนี้ (ดูหน้า Settings → ที่อยู่ Server)
  กล้องจะต่อ URI ท้ายให้เองตามสเปก ไม่ต้องตั้ง "Path" เหมือน Excelsoo Mode 5

เปิดไม้กั้นตอน auto-open = แปะ "OpenStrobe":true ใน JSON response ของ push
TollgateInfo (สเปกหน้า 11-12: Definition of checkpoint ANPR reply response)
ดู app/services/dahua_its.py สำหรับกลไก contextvar bridge

อ้างอิง: Dahua ITS Integration Protocol (ITSAPI) V1.22
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import json as _json
import logging
import re
import threading
import time
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from app.database import SessionLocal
from app.models import CameraConfig, SystemSetting
from app.services import camera_vendor
from app.services.anpr_listener import dispatch_event
from app.services.plate_match import normalize_plate
from app.services.dahua_its import begin_response_scope, end_response_scope, mark_seen

logger = logging.getLogger(__name__)


# ============================================================
# ยี่ห้อกล้องที่ระบบเลือกอยู่ (Settings → ยี่ห้อกล้อง) — ถ้าไม่ใช่ Dahua ก็ไม่ต้องรับ push
# นี้เลย (กันกรณีสลับยี่ห้อแล้วยังมีกล้อง Dahua ตัวเก่ายิงเข้ามาปนกับของใหม่)
# ============================================================
_vendor_warn_ts = {"t": 0.0}


def _require_dahua_vendor(request: Request):
    """ถ้ายี่ห้อที่เลือกอยู่ไม่ใช่ Dahua → ตอบ 404 แต่ต้อง "ตะโกน" ใน log ด้วย
    ไม่งั้นจะดูเหมือนกล้องไม่ส่งอะไรเข้ามาเลย (สาเหตุที่พบบ่อยที่สุดของ "ไม่มีทะเบียน")
    """
    v = camera_vendor.current_vendor()
    if v != camera_vendor.VENDOR_DAHUA:
        ip = request.client.host if request.client else None
        # นับว่า "มี push เข้ามาแต่ถูกปฏิเสธ" — หน้า Settings จะเตือนให้เห็นชัด
        camera_vendor.note_push(ip, "REJECTED " + request.url.path, rejected=True)
        now = time.monotonic()
        if now - _vendor_warn_ts["t"] > 30:
            _vendor_warn_ts["t"] = now
            logger.warning(
                "[dahua-its] มี request จากกล้อง Dahua (%s) เข้ามา แต่ยี่ห้อที่ระบบเลือกคือ '%s' "
                "→ ตอบ 404 และไม่บันทึกทะเบียน — แก้ที่หน้า Settings → ชุดอุปกรณ์ → "
                "Model ตรวจจับ = Dahua ITC", ip, v,
            )
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(prefix="/NotificationInfo", tags=["dahua-itsapi"],
                   dependencies=[Depends(_require_dahua_vendor)])


# ============================================================
# Duplicate-plate filter — กันกล้องยิงป้ายเดิมซ้ำถี่ ๆ (ดู Settings → ANPR)
# (ใช้ SystemSetting key เดียวกับตอนเป็น Excelsoo: 'dup_filter_seconds')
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
    key = (camera_key, normalize_plate(plate))
    now = time.monotonic()
    with _dup_lock:
        last = _recent_plates.get(key)
        _recent_plates[key] = now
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
# (ใช้ SystemSetting key เดียวกัน: 'camera_min_interval_seconds')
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
            return True
        _cam_recent[camera_key] = now
        return False


# ============================================================
# Manual-snap filter — กล้องยิงทั้ง "ANPR event" (รถวิ่งผ่านจริง) และ "manual event" (สั่งถ่าย
# ด้วยมือ/ทดสอบจากหน้าเว็บกล้อง/ปุ่มกด) มาที่ TollgateInfo เดียวกัน ระบบนี้ต้องการเฉพาะ ANPR
# เดิมไม่แยก → manual event ถูกนับเป็นรถผ่านจริง (เกิด event/ใบเสร็จเกิน) และยังไปกินช่วง
# dup-filter/cooldown ทำให้ ANPR event จริงที่ตามมาถูกตัดทิ้งเป็น "ซ้ำ"
# ============================================================
_MANUAL_KEY_RE = re.compile(r"(snap|trigger|capture|event|alarm)[_ ]?(type|mode|source|kind)|manual", re.I)
_SKIP_KEYS = {"Content", "NormalPic", "CutoutPic", "CombinPic", "BoundingBox"}
_ignore_manual_cache = {"val": None, "ts": 0.0}


def _ignore_manual_enabled() -> bool:
    """SystemSetting 'ignore_manual_snap' (ดีฟอลต์ เปิด) — ปิดได้ถ้าฟิลเตอร์ตัดผิดจนรถจริงไม่ผ่าน"""
    now = time.monotonic()
    if _ignore_manual_cache["val"] is None or now - _ignore_manual_cache["ts"] > 10:
        val = True
        try:
            with SessionLocal() as db:
                row = db.query(SystemSetting).filter(SystemSetting.key == "ignore_manual_snap").first()
                if row and row.value not in (None, ""):
                    val = str(row.value).strip().lower() not in ("0", "false", "off", "no")
        except Exception:
            val = True
        _ignore_manual_cache["val"] = val
        _ignore_manual_cache["ts"] = now
    return _ignore_manual_cache["val"]


def _scan_scalars(d, path="", depth=0):
    """ไล่ field ที่เป็นค่าเดี่ยว (ข้ามรูปภาพ/ข้อมูลก้อนใหญ่) คืน (path, key, value)"""
    if depth > 8:
        return
    if isinstance(d, list):
        for i, item in enumerate(d):
            yield from _scan_scalars(item, f"{path}{i}.", depth + 1)
        return
    if not isinstance(d, dict):
        return
    for k, v in d.items():
        if k in _SKIP_KEYS:
            continue
        if isinstance(v, (dict, list)):
            yield from _scan_scalars(v, f"{path}{k}.", depth + 1)
        elif not isinstance(v, (list, bytes)):
            yield f"{path}{k}", k, v


def _manual_snap_reason(body: dict) -> str | None:
    """คืนเหตุผล (ข้อความ) ถ้า push นี้เป็นการถ่ายแบบ manual — None = เป็น ANPR ปกติ
    ดู field ที่บอกชนิด/ที่มาของการ snap (SnapType/TriggerType/CaptureType/EventType ฯลฯ)
    ว่ามีค่าที่มีคำว่า "manual" หรือไม่ ถ้ากล้องไม่ได้ส่ง field แบบนี้มา = ถือเป็น ANPR ตามเดิม
    """
    for path, key, val in _scan_scalars(body):
        if not _MANUAL_KEY_RE.search(key):
            continue
        sval = str(val).strip().lower()
        if ("manual" in sval or sval in {"force", "forced", "forcesnap"}
                or (re.search("manual", key, re.I) and sval in ("1", "true", "yes", "on"))):
            return f"{path}={val}"
    return None


# ============================================================
# Camera resolution — จับคู่ push กับ CameraConfig จาก source IP (เหมือนตอน Excelsoo)
# ============================================================
def _resolve_camera(client_host: str | None, device_ip: str | None) -> dict | None:
    with SessionLocal() as db:
        rows = db.query(CameraConfig).all()
        match = None
        for cand in (client_host, device_ip):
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


def _host(request: Request) -> str | None:
    return request.client.host if request.client else None


def _decode_b64(s: str | None) -> bytes:
    """ถอด base64 มาตรฐาน (ต่างจาก Excelsoo ที่ mangle '+'/'/'/'=') — ตรวจ JPEG magic ยืนยัน"""
    if not s:
        return b""
    padded = s + "=" * (-len(s) % 4)
    try:
        raw = base64.b64decode(padded)
    except (binascii.Error, ValueError):
        return b""
    return raw if raw[:2] == b"\xff\xd8" else b""


def _sub(d: dict, key: str) -> dict:
    """ดึง sub-object แบบทนทาน: รองรับทั้งกรณี Plate/SnapInfo อยู่ top-level (ตามสเปก) หรือ
    ซ้อนอยู่ใต้ 'Picture' (เฟิร์มแวร์บางรุ่นส่งผิดสเปก) — เอาแบบเดียวกับ branch Dahua-V1
    ที่เคยอ่านป้ายได้จริงกับกล้องรุ่นนี้
    """
    if not isinstance(d, dict):
        return {}
    if isinstance(d.get(key), dict):
        return d[key]
    pic = d.get("Picture")
    if isinstance(pic, dict) and isinstance(pic.get(key), dict):
        return pic[key]
    return {}


def _classify_vehicle_type(raw: str | None) -> str | None:
    """แปลงค่า Vehicle.VehicleType ที่กล้องตรวจจับเอง (สเปก Appendix 1.5) -> "car"/"motorcycle"

    สำคัญสำหรับรถที่ "ไม่ได้ลงทะเบียน" (ผู้มาติดต่อ/visitor) ที่วิ่งผ่านเลนกล้องร่วม
    (car_entry/car_exit ใช้ทั้งรถยนต์+มอเตอร์ไซค์) — ไม่มีทะเบียนใน plate_list ให้ตรวจสอบ
    ถ้าไม่อ่านค่านี้ ระบบจะ fallback ไปเดาจากเลนกล้องอย่างเดียว (ผิดได้ถ้ามอไซค์วิ่งผ่านเลน
    รถยนต์) ดู APPENDIX 1.5 VEHICLETYPE VALUE CLASSIFICATION ในสเปก ITSAPI:
    "Unknown|PassengerCar|LargeTruck|MidTruck|SaloonCar|Microbus|MicroTruck|Tricycle|
     Motor|Passerby|SUV-MPV|MidPassengerCar|TankCar|SUV|MPV|Bus|Pickup|MiniCarriage|..."
    """
    if not raw:
        return None
    v = raw.strip().lower()
    if not v or v == "unknown":
        return None
    if "motor" in v or "tricycle" in v:   # "Motor" = มอเตอร์ไซค์, "Tricycle" = สามล้อ
        return "motorcycle"
    return "car"   # ค่าอื่น ๆ ทั้งหมดเป็นรถ 4 ล้อขึ้นไป (PassengerCar/SUV/Truck/Bus/...)


def _norm_confidence(val) -> int | None:
    """Confidence ของ ANPR TollgateInfo (สเปก 5.3) อยู่ช่วง 0-255 -> สเกลเป็น % (0-100)
    เช็คก่อนว่าเกิน 100 ไหมค่อยสเกล เผื่อเฟิร์มแวร์บางรุ่นส่งมาเป็น % (0-100) อยู่แล้วไม่ตรงสเปก
    """
    try:
        c = int(val)
    except (TypeError, ValueError):
        return None
    if c <= 0:
        return 0
    if c > 100:
        c = round(c / 255 * 100)
    return max(0, min(100, c))


def _ack(**extra) -> JSONResponse:
    body = {
        "Result": True, "Message": "Success",
        "RspTime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    body.update(extra)
    return JSONResponse(body)


async def _read_json(request: Request) -> dict:
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        logger.warning("[dahua-its] invalid JSON body from %s", _host(request))
        return {}


# ============================================================
@router.post("/DeviceInfo")
async def device_info(request: Request):
    body = await _read_json(request)
    camera_vendor.note_push(_host(request), "/NotificationInfo/DeviceInfo")
    mark_seen(_host(request))
    logger.info("[dahua-its] DeviceInfo from %s: %s", _host(request),
                {k: body.get(k) for k in ("DeviceName", "DeviceModel", "DeviceType", "DeviceID")})
    return _ack(DeviceID=body.get("DeviceID"))


@router.post("/KeepAlive")
async def keep_alive(request: Request):
    body = await _read_json(request)
    camera_vendor.note_push(_host(request), "/NotificationInfo/KeepAlive")
    mark_seen(_host(request))
    return JSONResponse({"Active": True, "DeviceID": body.get("DeviceID")})


@router.post("/TollgateInfo")
async def tollgate_info(request: Request):
    """ผลอ่านป้าย + ภาพ — event หลักของระบบนี้ (บันทึก event + auto-open ไม้กั้น)"""
    body = await _read_json(request)
    client_host = _host(request)
    camera_vendor.note_push(client_host, "/NotificationInfo/TollgateInfo")
    mark_seen(client_host)

    cfg = _resolve_camera(client_host, body.get("IPAddress"))
    if not cfg:
        with SessionLocal() as db:
            configured = [f"{r.key}={r.ip}({'ON' if r.enabled else 'OFF'})"
                          for r in db.query(CameraConfig).all()]
        logger.warning("[dahua-its] TollgateInfo from unknown IP %s (body.IPAddress=%s) "
                       "— no camera matched. Configured cameras: %s",
                       client_host, body.get("IPAddress"), configured)
        return _ack(Result=False, Message="Unknown camera IP", OpenStrobe=False)

    # กล้องตัวนี้มีการติดต่อเข้ามา (ให้หน้า Settings เห็นแม้ IP ต้นทางไม่ตรง config)
    camera_vendor.note_camera(cfg["ip"], "/NotificationInfo/TollgateInfo")

    # บันทึก field ชนิด/ที่มาของ snap ที่กล้องส่งมา (ไม่รวมรูป) 1 บรรทัดต่อ push — ไว้ตรวจว่ากล้อง
    # ระบุ manual ด้วย field ชื่ออะไร ถ้าฟิลเตอร์ด้านล่างยังไม่จับ ให้ดูชื่อ field จากบรรทัดนี้
    logger.info("[%s] TollgateInfo fields: %s", cfg["key"],
                {p: v for p, k, v in _scan_scalars(body) if k != "PlateNumber"})

    # ตัด manual event ทิ้งก่อนเข้า dup-filter/cooldown เพื่อไม่ให้มันกินช่วงกันซ้ำของ ANPR จริง
    if _ignore_manual_enabled():
        reason = _manual_snap_reason(body)
        if reason:
            logger.info("[%s] TollgateInfo ignored — manual snap (%s)", cfg["key"], reason)
            return _ack(DeviceID=body.get("DeviceID"), OpenStrobe=False)

    plate_info = _sub(body, "Plate")
    plate = (plate_info.get("PlateNumber") or "").strip()
    if not plate:
        # หมายเหตุ: ไม่เช็ค Plate.IsExist แยกต่างหาก — สเปกบอกว่าเป็น field บังคับ (Yes) แต่
        # เฟิร์มแวร์จริงบางรุ่นส่งมาไม่ตรงสเปกเป๊ะ (ค่าหาย/เป็น false ทั้งที่มี PlateNumber จริง)
        # ยึด PlateNumber ไม่ว่างเป็นเกณฑ์เดียวพอ (เหมือน branch Dahua-V1 ที่เคยอ่านป้ายได้จริง)
        logger.info("[%s] TollgateInfo ignored — no PlateNumber (IsExist=%s)",
                    cfg["key"], plate_info.get("IsExist"))
        return _ack(DeviceID=body.get("DeviceID"), OpenStrobe=False)

    # เก็บสถิติ "อ่านทะเบียนได้ล่าสุด" ไว้โชว์ในหน้า Settings (ก่อนตัวกรอง dup/cooldown)
    camera_vendor.note_plate(cfg["ip"], plate)

    is_dup, window = _is_duplicate(cfg["key"], plate)
    if is_dup:
        logger.info("[%s] duplicate plate %s within %ds — skipped", cfg["key"], plate, window)
        return _ack(DeviceID=body.get("DeviceID"), PlateNumber=plate, OpenStrobe=False)

    if _camera_cooldown(cfg["key"]):
        logger.info("[%s] plate %s within camera cooldown — skipped (คันเดิมอ่านซ้ำ)",
                    cfg["key"], plate)
        return _ack(DeviceID=body.get("DeviceID"), PlateNumber=plate, OpenStrobe=False)

    vehicle = _sub(body, "Vehicle")
    snap = _sub(body, "SnapInfo")
    pic = body.get("Picture") if isinstance(body.get("Picture"), dict) else body

    scene_jpeg = _decode_b64((pic.get("NormalPic") or {}).get("Content"))
    if not scene_jpeg:
        combin = pic.get("CombinPic") or []
        if combin:
            scene_jpeg = _decode_b64(combin[0].get("Content"))
    plate_jpeg = _decode_b64((pic.get("CutoutPic") or {}).get("Content"))
    if scene_jpeg:
        mark_seen(cfg["ip"], frame=scene_jpeg)

    raw_min = {
        "DeviceID": body.get("DeviceID"), "SnapInfo": snap, "Vehicle": vehicle,
        "Plate": {k: v for k, v in plate_info.items() if k != "BoundingBox"},
    }
    event = {
        "event_type": "ANPR",
        "ip_address": cfg["ip"],
        "license_plate": plate,
        "plate_color": plate_info.get("PlateColor"),
        "direction": snap.get("Direction"),
        "confidence": _norm_confidence(plate_info.get("Confidence")),
        "lane": snap.get("LanNo"),
        "country": plate_info.get("Region"),
        # ประเภทรถที่กล้องตรวจจับเองจากภาพ (ไม่ใช่ค่ายืนยันจากคน) — ใช้เป็นชั้นสำรอง "ก่อนเดา
        # จากเลนกล้อง แต่หลังทะเบียนที่ลงทะเบียนไว้" สำคัญกับรถที่ไม่ได้ลงทะเบียน (ผู้มาติดต่อ)
        # ซึ่งไม่มีข้อมูลใน plate_list ให้ตรวจสอบ — ดูลำดับความสำคัญเต็มใน _dispatch()
        # ของ anpr_listener.py (ตั้งใจแยกชื่อ field จาก "vehicle_type" เพราะอันนั้นสงวนไว้
        # สำหรับค่าที่ "คนยืนยันเอง" เช่น flow แตะบัตร/กรอกมือของมอเตอร์ไซค์ ซึ่งต้อง priority
        # สูงกว่าค่าที่กล้อง AI เดาเอง)
        "detected_vehicle_type": _classify_vehicle_type(vehicle.get("VehicleType")),
        "raw_xml": _json.dumps(raw_min, ensure_ascii=False, default=str)[:20000],
    }

    # dispatch_event() เป็นงาน blocking ล้วน (ยิง CGI เปิดไม้กั้นผ่านเน็ตเวิร์ก + เข้ารหัส/เซฟ
    # JPEG + เขียน DB) ถ้าเรียกตรง ๆ ในนี้ (เป็น async def) จะบล็อก event loop เส้นเดียวของ
    # ทั้งเซิร์ฟเวอร์ทั้งหมด — ตอนรถเข้า-ออกถี่ ๆ event เหล่านี้จะเข้าคิวชนกัน ทำให้ "ทุก request
    # ทุกเครื่อง" (ป้อมหน้า + back office) ค้างพร้อมกันหมด ไม่ใช่แค่ของกล้องตัวนั้น จึงต้องรัน
    # ในเธรดแยกด้วย asyncio.to_thread — ปลดล็อก event loop ให้รับ request อื่นได้ระหว่างรอ
    # ผลลัพธ์ (holder["open"]) ยังใช้ได้ปกติเพราะ contextvars ถูก copy เข้าเธรดใหม่ให้อัตโนมัติ
    # (ดู begin_response_scope/holder ใน app/services/dahua_its.py — ออกแบบรองรับ thread นี้ไว้
    # แล้วตั้งแต่แรกผ่าน asyncio.run_coroutine_threadsafe ตอน broadcast websocket)
    holder, token = begin_response_scope()
    try:
        loop = asyncio.get_running_loop()
        await asyncio.to_thread(dispatch_event, cfg["key"], cfg, event, scene_jpeg, loop,
                                plate_jpeg=plate_jpeg)
    finally:
        end_response_scope(token)

    logger.info("[%s] TollgateInfo plate=%s from %s -> OpenStrobe=%s",
                cfg["key"], plate, client_host, holder["open"])
    return _ack(DeviceID=body.get("DeviceID"), PlateNumber=plate, OpenStrobe=holder["open"])


# ============================================================
# push ชนิดอื่นที่สเปกนี้รองรับ แต่ระบบลานจอดรถ+ไม้กั้นนี้ไม่ได้ใช้งาน
# (จอดในช่อง/แจ้งเตือนผิดปกติ/ป้ายแดง/สถิติจราจร/สถานะช่องจอดตามคาบเวลา)
# ack เฉย ๆ กันกล้อง retry/alarm เผื่อฟีเจอร์เหล่านี้ถูกเปิดไว้บนกล้องโดยไม่ตั้งใจ
# ============================================================
@router.post("/ParkingInfo")
async def parking_info(request: Request):
    await _read_json(request)
    camera_vendor.note_push(_host(request), "/NotificationInfo/ParkingInfo")
    mark_seen(_host(request))
    return _ack()


@router.post("/AlarmInfo")
async def alarm_info(request: Request):
    await _read_json(request)
    camera_vendor.note_push(_host(request), "/NotificationInfo/AlarmInfo")
    mark_seen(_host(request))
    return _ack()


@router.post("/TrafficViolationInfo")
async def traffic_violation_info(request: Request):
    await _read_json(request)
    return _ack()


@router.post("/TrafficFluxInfo")
async def traffic_flux_info(request: Request):
    await _read_json(request)
    return _ack()


@router.post("/TimedParkingSpaceInfo")
async def timed_parking_space_info(request: Request):
    await _read_json(request)
    return _ack()
