"""
Hikvision DS-TMC200-E1 ANPR push (alarm host / HTTP listening) endpoint
========================================================================
กล้อง Hikvision DS-TMC200-E1 (ANPR Barrier Vehicle Detection Unit) POST event มาเองที่
path ที่ตั้งไว้ในหน้ากล้อง เป็น multipart/form-data: ส่วนแรกเป็น XML
"EventNotificationAlert" (ผลอ่านป้าย) ตามด้วยรูปแนบ (ภาพรวมรถ + ภาพป้ายระยะใกล้ ถ้ากล้อง
ตั้งให้แนบ) — ต่างจาก Dahua ITC เดิมที่เป็น JSON ไปที่ URI คงที่ตามสเปก

ตั้งค่าฝั่งกล้อง (หน้าเว็บกล้อง → Configuration → Network → Advanced Settings →
Notify Surveillance Center):
  Destination IP = IP เครื่อง server, Port = พอร์ตของระบบนี้ (ดูหน้า Settings → ที่อยู่ Server)
  URL  = /hikvision/event/<camera_key>   (camera_key ตรงกับ key ที่ตั้งไว้ใน Settings →
         ตั้งค่ากล้อง เช่น car_entry / car_exit / mc_entry / mc_exit — ใช้ path เพื่อ map
         กล้องแทนการพึ่ง source IP ล้วน ๆ แต่ยัง fallback ไปหาโดย IP ได้ถ้ากล้องรุ่นนั้น
         ตั้ง URL เองไม่ได้ — ใช้ /hikvision/event เฉย ๆ แล้วให้ระบบจับคู่จาก IP)
  เปิด event ANPR (Configuration → Event → Smart Event → ANPR) + ตั้ง "Upload Picture"
  ไม่งั้นภาพไม่แนบมากับ push

เปิดไม้กั้นตอน auto-open = ยิง ISAPI IO output trigger ตรงผ่าน HikvisionClient.control_barrier
(ดู app/services/hikvision.py) เรียกจาก anpr_listener.dispatch_event — ต่างจาก Dahua ที่ฝัง
"OpenStrobe" ใน JSON reply ของ push (Hikvision ไม่มี field แบบนั้นในสเปกนี้ ต้องยิงคำสั่งจริง)

อ้างอิง: Hikvision ISAPI EventNotificationAlert (ANPR event)
"""
from __future__ import annotations

import asyncio
import email
import json as _json
import logging
import threading
import time
from xml.etree import ElementTree

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

from app.database import SessionLocal
from app.models import CameraConfig, SystemSetting
from app.services import camera_vendor
from app.services.anpr_listener import dispatch_event
from app.services.hikvision import mark_seen

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/hikvision", tags=["hikvision-isapi"])


# ============================================================
# Duplicate-plate filter — กันกล้องยิงป้ายเดิมซ้ำถี่ ๆ (ดู Settings → ANPR)
# (ใช้ SystemSetting key เดียวกับตอนเป็น Dahua/Excelsoo: 'dup_filter_seconds')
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
# Camera resolution — จับคู่ push กับ CameraConfig จาก path key ก่อน ไม่งั้นจาก source IP
# ============================================================
def _resolve_camera(camera_key: str | None, client_host: str | None,
                     device_ip: str | None) -> dict | None:
    with SessionLocal() as db:
        rows = db.query(CameraConfig).all()
        match = None
        if camera_key:
            match = next((r for r in rows if r.key == camera_key), None)
        if match is None:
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


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _xml_to_dict(elem: ElementTree.Element) -> dict:
    """แปลง XML element เป็น dict (ตัด namespace ออก) — tag ที่ซ้ำกัน (เช่น pictureInfoList
    มี <pictureInfo> สองอัน) จะรวมเป็น list แทนที่จะทับกันเหลืออันเดียว"""
    out: dict = {}
    for child in elem:
        tag = _strip_ns(child.tag)
        value = _xml_to_dict(child) if len(child) else (child.text or "").strip()
        if tag in out:
            if isinstance(out[tag], list):
                out[tag].append(value)
            else:
                out[tag] = [out[tag], value]
        else:
            out[tag] = value
    return out


def _picture_type_map(anpr: dict) -> dict[str, str]:
    """คืน map ชื่อไฟล์ -> ประเภทภาพ (licensePlatePicture/detectionPicture) จาก
    <pictureInfoList> ใน ANPR XML (สเปกทางการ) — ใช้จับคู่กับ Content-Disposition
    filename ของแต่ละ part ให้แม่นกว่าอิงลำดับ part เฉย ๆ (สเปกจริงส่ง licensePlatePicture
    (ภาพป้ายระยะใกล้) มาก่อน แล้วค่อย detectionPicture (ภาพรวมรถ) ตามหลัง)
    """
    info_list = (anpr.get("pictureInfoList") or {}).get("pictureInfo")
    if not info_list:
        return {}
    entries = info_list if isinstance(info_list, list) else [info_list]
    out = {}
    for entry in entries:
        if isinstance(entry, dict):
            fname, ptype = entry.get("fileName"), entry.get("type")
            if fname and ptype:
                out[fname] = ptype
    return out


def _parse_multipart(content_type: str, body: bytes) -> tuple[dict, bytes, bytes]:
    """แยก multipart/form-data ของ Hikvision push: คืน (event_dict, scene_jpeg, plate_jpeg)

    ใช้ email.message_from_bytes กับ header Content-Type จริง (multipart body มีโครงสร้าง
    แบบเดียวกับ MIME message) — ทนทานกว่าการ parse ด้วย boundary เอง เพราะไม่ต้องพึ่งชื่อ
    part (กล้องบางรุ่นไม่ใส่ Content-Disposition ให้ part XML)

    scene/plate ภาพจับคู่ด้วย filename เทียบกับ pictureInfoList ในตัว XML เอง (ทนทานสุด) —
    ถ้าจับคู่ไม่ได้ (กล้องบางรุ่นไม่ส่ง filename/pictureInfoList) fallback เป็นลำดับตามสเปกจริง
    คือ licensePlatePicture (close-up ป้าย) มาก่อน detectionPicture (ภาพรวมรถ) ตามหลัง
    """
    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode()
    msg = email.message_from_bytes(header + body)

    event: dict = {}
    images: list[tuple[str | None, bytes]] = []
    parts = msg.get_payload() if msg.is_multipart() else [msg]

    for part in parts:
        ctype = (part.get_content_type() or "").lower()
        payload = part.get_payload(decode=True) or b""
        if not payload:
            continue
        if payload[:2] == b"\xff\xd8" or ctype.startswith("image/"):
            images.append((part.get_filename(), payload))
        elif "xml" in ctype or ctype.startswith("text/"):
            try:
                root = ElementTree.fromstring(payload)
                event = _xml_to_dict(root)
                event["_tag"] = _strip_ns(root.tag)
            except ElementTree.ParseError:
                logger.warning("[hikvision] XML parse failed for part (content-type=%s)", ctype)

    type_map = _picture_type_map(event.get("ANPR") or {})
    scene_jpeg = b""
    plate_jpeg = b""
    leftover: list[bytes] = []
    for fname, payload in images:
        ptype = type_map.get(fname) if fname else None
        if ptype == "detectionPicture":
            scene_jpeg = payload
        elif ptype == "licensePlatePicture":
            plate_jpeg = payload
        else:
            leftover.append(payload)

    # fallback ตามลำดับสเปกจริง (plate close-up มาก่อน) สำหรับ part ที่จับคู่ metadata ไม่ได้
    for payload in leftover:
        if not plate_jpeg:
            plate_jpeg = payload
        elif not scene_jpeg:
            scene_jpeg = payload
    return event, scene_jpeg, plate_jpeg


def _find_plate(anpr: dict) -> str:
    """ชื่อฟิลด์ป้ายทะเบียนหลักตามสเปกทางการคือ licensePlate — เผื่อรุ่น/เฟิร์มแวร์อื่นต่างไป
    ลองชื่อที่เจอบ่อยรองลงมาด้วย"""
    for k in ("licensePlate", "license", "plateNo", "plateNumber"):
        v = anpr.get(k)
        if v:
            return str(v).strip()
    return ""


def _norm_confidence(val) -> int | None:
    """confidenceLevel ของ Hikvision ANPR เป็น % (0-100) อยู่แล้ว — ต่างจาก Dahua (0-255)"""
    try:
        c = int(float(val))
    except (TypeError, ValueError):
        return None
    return max(0, min(100, c))


def _classify_vehicle_type(raw) -> str | None:
    """แปลงค่า Hikvision ANPR VehicleType (สเปก: 0-other, 1-small, 2-large, 3-pedestrian,
    4-two wheeler, 5-tricycle) -> "car"/"motorcycle"

    สำคัญสำหรับรถที่ "ไม่ได้ลงทะเบียน" (ผู้มาติดต่อ/visitor) ที่วิ่งผ่านเลนกล้องร่วม
    (car_entry/car_exit ใช้ทั้งรถยนต์+มอเตอร์ไซค์) — ไม่มีทะเบียนใน plate_list ให้ตรวจสอบ
    ถ้าไม่อ่านค่านี้ ระบบจะ fallback ไปเดาจากเลนกล้องอย่างเดียว (ผิดได้ถ้ามอไซค์วิ่งผ่านเลน
    รถยนต์) — vehicleType อยู่ใน ANPR->vehicleInfo.vehicleType ตามสเปก Fast guide
    """
    if raw is None or raw == "":
        return None
    # อาจเป็น int (0-5) หรือ string ("vehicle"/"motorcycle" ในบางเฟิร์มแวร์)
    if isinstance(raw, str):
        v = raw.strip().lower()
        if not v or v == "unknown" or v == "0":
            return None
        if "motor" in v or "tricycle" in v or "wheel" in v or v in ("4", "5"):
            return "motorcycle"
        return "car"
    try:
        i = int(raw)
    except (TypeError, ValueError):
        return None
    if i in (4, 5):
        return "motorcycle"
    if i in (1, 2):
        return "car"
    return None


def _ack() -> PlainTextResponse:
    """Hikvision ไม่มี field แบบ OpenStrobe ให้ตอบกลับ (ต่างจาก Dahua) — 200 OK เฉย ๆ ก็พอ"""
    return PlainTextResponse("OK", status_code=200)


async def _handle_event(request: Request, camera_key: str | None) -> PlainTextResponse:
    content_type = request.headers.get("content-type", "")
    body = await request.body()
    client_host = _host(request)
    camera_vendor.note_push(client_host, "/hikvision/event")

    # ยี่ห้อกล้องที่ระบบเลือกอยู่ (Settings → ยี่ห้อกล้อง) — ถ้าไม่ใช่ Hikvision ก็ตอบ 200
    # เปล่า ๆ ไม่ประมวลผล (กันกล้องตัวเก่ายิงเข้ามาปนหลังสลับยี่ห้อ) ยังตอบ 200 เพื่อไม่ให้
    # กล้อง retry รัว ๆ / ขึ้น alarm
    if camera_vendor.current_vendor() != camera_vendor.VENDOR_HIKVISION:
        logger.info("[hikvision] event from %s ignored — ยี่ห้อที่ระบบเลือกอยู่คือ %s",
                    client_host, camera_vendor.current_vendor())
        return _ack()

    if "multipart" in content_type.lower():
        event, scene_jpeg, plate_jpeg = _parse_multipart(content_type, body)
    else:
        # heartbeat/keepalive บางรุ่นส่งเป็น XML เดี่ยว ไม่ใช่ multipart
        event, scene_jpeg, plate_jpeg = {}, b"", b""
        try:
            root = ElementTree.fromstring(body)
            event = _xml_to_dict(root)
            event["_tag"] = _strip_ns(root.tag)
        except ElementTree.ParseError:
            pass

    device_ip = event.get("ipAddress")
    mark_seen(client_host or device_ip, frame=scene_jpeg or None)

    event_type = (event.get("eventType") or event.get("_tag") or "").strip().upper()
    anpr = event.get("ANPR") or {}
    if event_type and event_type not in ("ANPR",):
        return _ack()

    plate = _find_plate(anpr)
    if not plate:
        logger.debug("[hikvision] event from %s has no plate (eventType=%s) — skipped",
                     client_host, event_type)
        return _ack()

    cfg = _resolve_camera(camera_key, client_host, device_ip)
    if not cfg:
        logger.warning("[hikvision] ANPR event from unknown camera (key=%s ip=%s) — no camera matched",
                       camera_key, client_host)
        return _ack()

    # กล้องตัวนี้มีการติดต่อเข้ามา (ให้หน้า Settings เห็นแม้ IP ต้นทางไม่ตรง config)
    camera_vendor.note_camera(cfg["ip"], "/hikvision/event")

    is_dup, window = _is_duplicate(cfg["key"], plate)
    if is_dup:
        logger.info("[%s] duplicate plate %s within %ds — skipped", cfg["key"], plate, window)
        return _ack()

    # เก็บสถิติ "อ่านทะเบียนได้ล่าสุด" ไว้โชว์ในหน้า Settings (ก่อนตัวกรอง cooldown)
    camera_vendor.note_plate(cfg["ip"], plate)

    if _camera_cooldown(cfg["key"]):
        logger.info("[%s] plate %s within camera cooldown — skipped (คันเดิมอ่านซ้ำ)",
                    cfg["key"], plate)
        return _ack()

    if scene_jpeg:
        mark_seen(cfg["ip"], frame=scene_jpeg)

    raw_min = {
        "ANPR": anpr, "dateTime": event.get("dateTime"), "channelID": event.get("channelID"),
    }
    # ANPR.vehicleInfo.vehicleType = ประเภทรถที่กล้อง AI ตรวจจับเองจากภาพ (สเปก Fast guide)
    vinfo = anpr.get("vehicleInfo") or {}
    ev = {
        "event_type": "ANPR",
        "ip_address": cfg["ip"],
        "license_plate": plate,
        "plate_color": anpr.get("plateColor"),
        "direction": None,
        "confidence": _norm_confidence(anpr.get("confidenceLevel")),
        "lane": anpr.get("line"),
        "country": anpr.get("country"),
        # ประเภทรถที่กล้องตรวจจับเองจากภาพ (ไม่ใช่ค่ายืนยันจากคน) — ใช้เป็นชั้นสำรอง "ก่อนเดา
        # จากเลนกล้อง แต่หลังทะเบียนที่ลงทะเบียนไว้" สำคัญกับรถที่ไม่ได้ลงทะเบียน (ผู้มาติดต่อ)
        # ตั้งใจแยกชื่อจาก "vehicle_type" เพราะอันนั้นสงวนไว้สำหรับค่าที่ "คนยืนยันเอง" เช่น
        # flow แตะบัตร/กรอกมือมอเตอร์ไซค์ ที่ต้อง priority สูงกว่าค่าที่กล้อง AI เดาเอง
        "detected_vehicle_type": _classify_vehicle_type(vinfo.get("vehicleType")),
        "raw_xml": _json.dumps(raw_min, ensure_ascii=False, default=str)[:20000],
    }

    loop = asyncio.get_running_loop()
    dispatch_event(cfg["key"], cfg, ev, scene_jpeg, loop, plate_jpeg=plate_jpeg or None)

    logger.info("[%s] ANPR push plate=%s from %s", cfg["key"], plate, client_host)
    return _ack()


@router.post("/event/{camera_key}")
async def hikvision_event_by_key(request: Request, camera_key: str):
    """endpoint ตาม camera_key — ตั้งใน URL ของกล้องเป็น /hikvision/event/<key> เพื่อ map
    กล้องแบบชัดเจน ไม่พึ่ง source IP อย่างเดียว"""
    return await _handle_event(request, camera_key)


@router.post("/event")
async def hikvision_event(request: Request):
    """endpoint กลาง — ใช้เมื่อกล้องตั้ง URL เองไม่ได้ ระบบจะจับคู่กล้องจาก source IP แทน"""
    return await _handle_event(request, None)
