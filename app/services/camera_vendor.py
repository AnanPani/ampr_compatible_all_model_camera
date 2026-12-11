"""
Camera Vendor Adapter — รวม 3 ยี่ห้อกล้องไว้หลัง interface เดียว
=================================================================
โปรเจ็คเดิมแยกเป็น 3 repo (Dahua ITC / Excelsoo X83E / Hikvision DS-TMC200-E1) โดยที่
93% ของโค้ด (เว็บแอป, ฐานข้อมูล, คิดเงิน, สมาชิก, รายงาน) เหมือนกันทั้งหมด ต่างกันแค่
"ชั้นกล้อง" 3 อย่างเท่านั้น:

  1) การรับผลตรวจจับ (push/webhook) — path + รูปแบบข้อมูลต่างกัน
       dahua     : JSON  -> /NotificationInfo/TollgateInfo        (ITSAPI)
       excelsoo  : form  -> /excelsoo/push (หรือ path ใดก็ได้)     (Open API Mode 5)
       hikvision : multipart XML -> /hikvision/event/<camera_key>  (ISAPI)
  2) การเปิดไม้กั้น
       dahua     : CGI trafficSnap.cgi?action=openStrobe + OpenStrobe ใน reply
       excelsoo  : gpio_data ฝังใน response ของ push (ไม่มี CGI ให้ยิง)
       hikvision : ISAPI /ISAPI/ITC/Entrance/barrierGateCtrl
  3) การนำทะเบียนขึ้นไปเก็บในตัวกล้อง (เพื่อให้กล้องเปิดไม้กั้นเองได้ทันที)
       dahua     : TrafficRedList (recordUpdater.cgi / recordFinder.cgi)
       excelsoo  : whitelist_data ใน response ของ heartbeat
       hikvision : ISAPI /ISAPI/ITC/Entrance/VCL

ไฟล์นี้เป็น "จุดเดียว" ที่ตัดสินใจว่าโปรเจ็คที่รวมแล้วจะใช้ยี่ห้อไหน — ทุก router/service
เรียกผ่านที่นี่ ไม่มีที่ไหน import client ของยี่ห้อใดยี่ห้อหนึ่งตรง ๆ อีก (ยกเว้น push
handler ของยี่ห้อนั้นเอง) ทำให้:
  - admin เลือกยี่ห้อได้จากหน้า Settings (dropdown เดียวทั้งระบบ)
  - ไม้กั้น / การนำทะเบียนขึ้น IPC ล็อคตามยี่ห้อที่เลือก แต่เปิด-ปิดแยกได้
  - ถ้าเพิ่มยี่ห้อที่ 4 ในอนาคต แก้แค่ VENDOR_INFO + adapter ในไฟล์นี้

ค่าที่เก็บ: ตาราง system_settings (key-value)
  camera_vendor       "dahua" | "excelsoo" | "hikvision"   (default จาก env CAMERA_VENDOR)
  barrier_enabled     "1" | "0"   — สั่งเปิดไม้กั้นจาก server หรือไม่
  trust_list_enabled  "1" | "0"   — sync ทะเบียนขึ้นไปเก็บในตัวกล้องหรือไม่

อ่านค่าเหล่านี้บ่อยมาก (ทุก push event) จึงแคชไว้ 5 วินาที — set_device_settings()
ล้างแคชทันทีเมื่อ admin บันทึก
"""
from __future__ import annotations

import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

VENDOR_DAHUA = "dahua"
VENDOR_EXCELSOO = "excelsoo"
VENDOR_HIKVISION = "hikvision"
VENDORS = (VENDOR_DAHUA, VENDOR_EXCELSOO, VENDOR_HIKVISION)

_ENV_DEFAULT = (os.getenv("CAMERA_VENDOR", VENDOR_HIKVISION) or "").strip().lower()
DEFAULT_VENDOR = _ENV_DEFAULT if _ENV_DEFAULT in VENDORS else VENDOR_HIKVISION

# ====================================================================
# ข้อมูลต่อยี่ห้อ — ใช้ทั้งฝั่ง server (เลือก client/trust list) และฝั่ง UI (ข้อความ/
# push URL/คำแนะนำตั้งค่ากล้อง) เพื่อไม่ให้คำอธิบายยี่ห้อกระจายอยู่หลายที่
# ====================================================================
VENDOR_INFO: dict[str, dict] = {
    VENDOR_DAHUA: {
        "label": "Dahua ITC",
        "short": "Dahua",
        "model": "Dahua ITC413-PW4D",
        "protocol": "ITSAPI (JSON push)",
        "push_url_suffix": "/NotificationInfo/TollgateInfo",
        "push_url_per_camera": False,
        "can_pull_snapshot": True,
        "barrier_method": "CGI trafficSnap.cgi?action=openStrobe (+ ฟิลด์ OpenStrobe ใน reply)",
        "trust_list_method": "TrafficRedList ในตัวกล้อง (recordUpdater/recordFinder)",
        "camera_opens_itself": True,
        "has_led": False,
        "setup_steps": [
            "เข้าเว็บกล้อง → Setup/Event → ITC (หรือ Network → Center/Platform) "
            "ตั้ง Server Address/Port เป็น IP:Port ของเครื่องนี้ — กล้องต่อ URI ท้ายให้เอง "
            "(ไม่ต้องตั้ง Path)",
            "เปิด Upload picture (Normal/Cutout/Vehicle) ไม่งั้นภาพไม่ขึ้น",
            "ไม้กั้นเปิดผ่านฟิลด์ OpenStrobe ใน response ของ push นี้โดยตรง — "
            "ไม่ต้องตั้งโหมดไม้กั้นเพิ่มที่ฝั่งกล้อง",
            "ระบบ map กล้อง ↔ event จาก IP ต้นทางของ push — IP ในช่องด้านบนต้องตรงกับ IP จริงของกล้อง",
        ],
    },
    VENDOR_EXCELSOO: {
        "label": "Excelsoo X83E",
        "short": "Excelsoo",
        "model": "Excelsoo X83E",
        "protocol": "Open API Mode 5 (form-urlencoded push)",
        "push_url_suffix": "/excelsoo/push",
        "push_url_per_camera": False,
        "can_pull_snapshot": False,
        "barrier_method": "gpio_data io1=on ใน response ของ push (ไม่มี CGI)",
        "trust_list_method": "whitelist_data ใน response ของ heartbeat",
        "camera_opens_itself": False,
        "has_led": False,
        "setup_steps": [
            "เข้าเว็บกล้อง → Working mode = 5 (HTTP POST)",
            "Server Address/Port = IP:Port ของเครื่องนี้ และ Path = /excelsoo/push "
            "(ตั้งเป็น path อื่นก็ได้ ระบบมี catch-all รับไว้)",
            "ตั้ง \"Opens the entrance gate automatically\" = Control by server "
            "กล้องจึงจะเปิดไม้กั้นตาม gpio_data ที่ server ตอบกลับ",
            "แนะนำให้ตั้ง RTSP ไว้ด้วย (ช่องภาพสด) เพราะกล้องรุ่นนี้ไม่มี CGI ให้ดึงภาพเอง",
        ],
    },
    VENDOR_HIKVISION: {
        "label": "Hikvision DS-TMC200-E1",
        "short": "Hikvision",
        "model": "Hikvision DS-TMC200-E1",
        "protocol": "ISAPI (multipart XML push)",
        "push_url_suffix": "/hikvision/event/",
        "push_url_per_camera": True,
        "can_pull_snapshot": True,
        "barrier_method": "ISAPI /ISAPI/ITC/Entrance/barrierGateCtrl",
        "trust_list_method": "ISAPI VCL (Vehicle Control List)",
        "camera_opens_itself": True,
        "has_led": True,
        "setup_steps": [
            "เข้าเว็บกล้อง → Configuration → Network → Advanced Settings → "
            "Notify Surveillance Center",
            "Destination IP/Port = IP:Port ของเครื่องนี้ และ URL = /hikvision/event/<camera_key> "
            "(camera_key ตรงกับที่ตั้งในหน้า Settings → ตั้งค่ากล้อง) — "
            "ถ้ากล้องตั้ง URL เองไม่ได้ ใช้ /hikvision/event แล้วให้ระบบจับคู่จาก IP",
            "เปิด event ANPR (Configuration → Event → Smart Event → ANPR) + ตั้ง Upload Picture "
            "ไม่งั้นภาพไม่แนบมากับ push",
            "ไม้กั้นสั่งผ่าน ISAPI barrierGateCtrl ตรง ๆ — ไม่ต้องตั้งโหมดพิเศษที่กล้อง",
        ],
    },
}


# ====================================================================
# Cached settings
# ====================================================================
_CACHE_TTL = 5.0
_cache_lock = threading.Lock()
_cache: dict = {"ts": 0.0, "vendor": None, "barrier": True, "trust": True}


def _db_get(db, key: str, default: str) -> str:
    from app.models import SystemSetting

    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    return row.value if row and row.value else default


def _snapshot(force: bool = False) -> dict:
    """คืน (vendor, barrier_enabled, trust_list_enabled) จาก DB — แคช 5 วิ
    ถ้าฐานข้อมูลยังไม่พร้อม (ตอน import/ก่อน init_db) ใช้ค่า default จาก env แทน
    """
    now = time.monotonic()
    with _cache_lock:
        if not force and _cache["vendor"] and (now - _cache["ts"]) < _CACHE_TTL:
            return {"vendor": _cache["vendor"], "barrier": _cache["barrier"],
                    "trust": _cache["trust"]}

    vendor, barrier, trust = DEFAULT_VENDOR, True, True
    try:
        from app.database import SessionLocal

        with SessionLocal() as db:
            v = (_db_get(db, "camera_vendor", DEFAULT_VENDOR) or "").strip().lower()
            vendor = v if v in VENDORS else DEFAULT_VENDOR
            barrier = _db_get(db, "barrier_enabled", "1").strip() not in ("0", "false", "off", "no")
            trust = _db_get(db, "trust_list_enabled", "1").strip() not in ("0", "false", "off", "no")
    except Exception as e:  # noqa: BLE001
        logger.debug("camera_vendor: อ่านค่าจาก DB ไม่ได้ (%s) — ใช้ค่า default %s", e, vendor)

    with _cache_lock:
        _cache.update({"ts": now, "vendor": vendor, "barrier": barrier, "trust": trust})
    return {"vendor": vendor, "barrier": barrier, "trust": trust}


def reset_cache() -> None:
    with _cache_lock:
        _cache["vendor"] = None
        _cache["ts"] = 0.0


def current_vendor() -> str:
    return _snapshot()["vendor"]


def is_vendor(vendor: str) -> bool:
    return current_vendor() == vendor


# ====================================================================
# สถิติการรับ push (ไว้ตอบคำถาม "ทำไมไม่มีทะเบียนเข้ามา")
# --------------------------------------------------------------------
# push handler ของทุกยี่ห้อเรียก note_push()/note_plate() ทุกครั้งที่รับ request
# → หน้า Settings แสดงได้ว่า "ได้รับ push ล่าสุดกี่วินาทีที่แล้ว / ทะเบียนอะไร / path ไหน"
# ถ้าไม่เคยได้รับเลย = ปัญหาเครือข่าย/พอร์ต/ยี่ห้อ ไม่ใช่ตัวแปลงข้อมูล
# ====================================================================
_push_lock = threading.Lock()
_push_stats: dict[str, dict] = {}   # ip -> {count, last_at, last_path, plate, plate_at}


def note_push(ip: str | None, path: str = "", rejected: bool = False) -> None:
    """บันทึกว่ามี request จากกล้อง IP นี้เข้ามา (นับทุก request)
    rejected=True = เข้ามาแต่ถูกปฏิเสธเพราะยี่ห้อไม่ตรง (ใช้เตือนในหน้า Settings)
    """
    if not ip:
        return
    from datetime import datetime

    now = datetime.now().isoformat(timespec="seconds")
    with _push_lock:
        st = _push_stats.setdefault(ip, {"count": 0})
        st["count"] = int(st.get("count", 0)) + 1
        st["last_at"] = now
        st["last_path"] = path
        if rejected:
            st["rejected"] = int(st.get("rejected", 0)) + 1
            st["rejected_at"] = now
        else:
            st["ok_at"] = now


def note_plate(ip: str | None, plate: str) -> None:
    """บันทึกทะเบียนล่าสุดที่อ่านได้จาก push ของ IP นี้ (ไม่นับจำนวน request)"""
    if not ip or not plate:
        return
    from datetime import datetime

    now = datetime.now().isoformat(timespec="seconds")
    with _push_lock:
        st = _push_stats.setdefault(ip, {"count": 0})
        st["plate"] = plate
        st["plate_at"] = now
        st["last_at"] = now
        st["last_path"] = "plate"
        st["ok_at"] = now


def note_camera(ip: str | None, path: str = "") -> None:
    """บันทึก "กล้องตัวนี้มีการติดต่อเข้ามา" โดยไม่นับจำนวน request ซ้ำ

    ใช้เมื่อ IP ต้นทางของ request ไม่ตรงกับ IP ใน config กล้อง (เช่นผ่าน NAT/ทดสอบในเครื่อง)
    เพื่อให้หน้า Settings ยังเห็นกิจกรรมของกล้องตัวนั้นได้
    """
    if not ip:
        return
    from datetime import datetime

    now = datetime.now().isoformat(timespec="seconds")
    with _push_lock:
        st = _push_stats.setdefault(ip, {"count": 0})
        st["last_at"] = now
        st["last_path"] = path or "camera"
        st["ok_at"] = now


def lan_ip() -> str:
    """IP ของเครื่องนี้ในวง LAN (ใช้สร้าง/แสดง Push URL ที่กล้องต้องยิงเข้ามา)"""
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def push_stats() -> dict[str, dict]:
    """คืนสำเนาสถิติ (ปลอดภัยต่อการ serialize)"""
    with _push_lock:
        return {ip: dict(st) for ip, st in _push_stats.items()}


def barrier_enabled() -> bool:
    return bool(_snapshot()["barrier"])


def trust_list_enabled() -> bool:
    return bool(_snapshot()["trust"])


def vendor_info(vendor: str | None = None) -> dict:
    return VENDOR_INFO.get(vendor or current_vendor(), VENDOR_INFO[DEFAULT_VENDOR])


def capabilities() -> dict:
    """ข้อมูลสำหรับหน้า Settings — ยี่ห้อที่ใช้อยู่ + สิ่งที่ยี่ห้อนั้นทำได้"""
    v = current_vendor()
    info = vendor_info(v)
    return {
        "vendor": v,
        "label": info["label"],
        "model": info["model"],
        "protocol": info["protocol"],
        "barrier_method": info["barrier_method"],
        "trust_list_method": info["trust_list_method"],
        "can_pull_snapshot": info["can_pull_snapshot"],
        "camera_opens_itself": info["camera_opens_itself"],
        "has_led": info["has_led"],
        # ข้อมูลสำหรับสร้าง push URL / คำแนะนำตั้งค่ากล้องในหน้า Settings (ฝั่ง JS)
        "push_url_suffix": info["push_url_suffix"],
        "push_url_per_camera": info["push_url_per_camera"],
        "setup_steps": list(info["setup_steps"]),
        "options": [
            {"value": k, "label": VENDOR_INFO[k]["label"], "protocol": VENDOR_INFO[k]["protocol"]}
            for k in VENDORS
        ],
        "barrier_enabled": barrier_enabled(),
        "trust_list_enabled": trust_list_enabled(),
        # IP ของเครื่องนี้ในวง LAN — หน้า Settings ใช้สร้าง Push URL ให้กล้องเมื่อเปิดเว็บผ่าน
        # localhost/127.0.0.1 (ซึ่งกล้องใช้ไม่ได้)
        "lan_ip": lan_ip(),
    }


def save_settings(db, vendor: str | None = None, barrier_enabled_flag: bool | None = None,
                  trust_list_enabled_flag: bool | None = None) -> dict:
    """บันทึกค่าที่ admin เลือก (เรียกจาก PUT /api/settings/device) แล้วล้างแคชทันที"""
    if vendor is not None:
        v = (vendor or "").strip().lower()
        if v not in VENDORS:
            raise ValueError(f"ไม่รู้จักยี่ห้อกล้อง: {vendor}")
        _db_set(db, "camera_vendor", v)
    if barrier_enabled_flag is not None:
        _db_set(db, "barrier_enabled", "1" if barrier_enabled_flag else "0")
    if trust_list_enabled_flag is not None:
        _db_set(db, "trust_list_enabled", "1" if trust_list_enabled_flag else "0")
    db.commit()
    reset_cache()
    return capabilities()


def _db_set(db, key: str, value: str) -> None:
    from app.models import SystemSetting

    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if row:
        row.value = value
    else:
        db.add(SystemSetting(key=key, value=value))


# ====================================================================
# Client factory — ทุกยี่ห้อมี public API เดียวกัน:
#   get_snapshot(channel) / control_barrier(operation, barrier_gate_num) / ping() / diagnose()
# (ออกแบบไว้แบบนี้ตั้งแต่ต้นใน 3 repo เดิม — จึงสลับได้โดยแก้แค่จุดสร้าง client)
# ====================================================================
def make_client(cfg: dict):
    v = current_vendor()
    common = dict(
        ip=cfg.get("ip", ""), port=int(cfg.get("port", 80)),
        username=cfg.get("username", "admin"), password=cfg.get("password", ""),
        rtsp_url=cfg.get("rtsp_url"),
    )
    if v == VENDOR_EXCELSOO:
        from app.services.excelsoo import ExcelsooClient
        return ExcelsooClient(**common)
    if v == VENDOR_DAHUA:
        from app.services.dahua_its import DahuaITSClient
        return DahuaITSClient(**common, channel=int(cfg.get("channel", 1) or 1))
    from app.services.hikvision import HikvisionClient
    return HikvisionClient(**common, channel=int(cfg.get("channel", 1) or 1))


def mark_seen(ip: str | None, frame: bytes | None = None) -> None:
    """push handler ของแต่ละยี่ห้อเรียก — เพื่อให้ ping()/snapshot fallback รู้ว่ากล้องยังออนไลน์"""
    v = current_vendor()
    try:
        if v == VENDOR_DAHUA:
            from app.services.dahua_its import mark_seen as f
        elif v == VENDOR_EXCELSOO:
            from app.services.excelsoo import mark_seen as f
        else:
            from app.services.hikvision import mark_seen as f
        f(ip, frame)
    except Exception as e:  # noqa: BLE001
        logger.debug("mark_seen failed (%s): %s", v, e)


def get_last_frame(ip: str | None) -> bytes | None:
    """เฟรมล่าสุดที่กล้อง push มา — ใช้ fallback ตอนดึงภาพสดไม่ได้"""
    v = current_vendor()
    try:
        if v == VENDOR_DAHUA:
            from app.services.dahua_its import get_last_frame as f
        elif v == VENDOR_EXCELSOO:
            from app.services.excelsoo import get_last_frame as f
        else:
            from app.services.hikvision import get_last_frame as f
        return f(ip)
    except Exception as e:  # noqa: BLE001
        logger.debug("get_last_frame failed (%s): %s", v, e)
        return None


# ====================================================================
# Trust list (นำทะเบียนขึ้นไปเก็บในตัวกล้อง)
# ====================================================================
def _trust_module():
    v = current_vendor()
    if v == VENDOR_DAHUA:
        from app.services import dahua_trust_list as m
    elif v == VENDOR_EXCELSOO:
        from app.services import excelsoo_trust_list as m
    else:
        from app.services import hikvision_trust_list as m
    return m


def eligible_plates(db) -> dict[str, str]:
    """ทะเบียนที่ควรอยู่ในตัวกล้อง (VIP + Member ที่จ่ายแล้ว) — เกณฑ์เดียวกันทุกยี่ห้อ"""
    return _trust_module().eligible_plates(db)


def sync_all(db) -> list[dict]:
    """sync ทะเบียนลงกล้องทุกตัวตามวิธียี่ห้อที่เลือก (ปิด toggle อยู่ = ไม่ทำอะไร)"""
    if not trust_list_enabled():
        logger.info("[vendor:%s] trust-list ปิดอยู่ — ข้าม sync", current_vendor())
        return []
    return _trust_module().sync_all_cameras(db)


def trigger_trust_list_sync_async() -> None:
    """เตะ sync รอบใหม่หลังแก้ข้อมูลสมาชิก/บันทึกชำระ (member/payment router เรียก)"""
    if not trust_list_enabled():
        return
    fn = getattr(_trust_module(), "trigger_sync_async", None)
    if fn:
        fn()


def is_plate_in_trust_list(camera_key: str, plate: str) -> bool:
    """ทะเบียนนี้ถูก sync ขึ้นกล้องไปแล้วหรือยัง (ใช้กัน server สั่งเปิดซ้ำกับที่กล้องเปิดเอง)
    Excelsoo ไม่มีทางรู้ว่ากล้องเก็บอะไรไว้ (push-only, ไม่มี CGI query) → คืน False เสมอ
    """
    if not trust_list_enabled():
        return False
    fn = getattr(_trust_module(), "is_plate_in_camera_trust_list", None)
    if fn is None:
        return False
    try:
        return bool(fn(camera_key, plate))
    except Exception as e:  # noqa: BLE001
        logger.debug("is_plate_in_trust_list failed: %s", e)
        return False


def dump_trust_list(db, camera_key: str) -> dict:
    """ข้อมูลดีบั๊ก: เทียบ "ที่ควรมีในกล้อง" กับ "ที่กล้องมีจริง/ที่ push ไปแล้ว"
    โครงสร้างผลลัพธ์เหมือนกันทุกยี่ห้อ เพื่อให้ UI ใช้ร่วมกันได้
    """
    from app.models import CameraConfig

    v = current_vendor()
    row = db.query(CameraConfig).filter(CameraConfig.key == camera_key).first()
    if not row:
        return {"ok": False, "reason": "ไม่พบกล้อง"}
    desired = eligible_plates(db)
    cfg = {"ip": row.ip, "port": row.port, "username": row.username,
           "password": row.password, "key": row.key}

    actual: set[str] | None = None
    source = ""
    try:
        if v == VENDOR_DAHUA:
            from app.services.dahua_trust_list import _find_records
            found, reachable = _find_records(cfg)
            if not reachable:
                return {"ok": False, "camera_key": camera_key, "ip": row.ip,
                        "reason": "ต่อกล้องไม่ได้"}
            actual = set(found.keys())
            source = "อ่านจาก TrafficRedList ในกล้องโดยตรง"
        elif v == VENDOR_HIKVISION:
            from app.services.hikvision_trust_list import _get_last_pushed
            actual = _get_last_pushed(camera_key)
            source = "จากแคชที่ push ไปสำเร็จครั้งล่าสุด (ISAPI ไม่มี endpoint dump ทั้งลิสต์)"
        else:
            from app.services.excelsoo_trust_list import _last_synced
            actual = set((_last_synced or {}).get(row.ip, {}).keys())
            source = "จากคิว/แคชที่ส่งไปกับ heartbeat ครั้งล่าสุด (กล้อง push-only)"
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "camera_key": camera_key, "ip": row.ip,
                "reason": f"ตรวจสอบไม่สำเร็จ: {e}"}

    missing = sorted(p for p in desired if p not in actual)
    extra = sorted(p for p in actual if p not in desired)
    matched = sorted(p for p in desired if p in actual)
    return {
        "ok": True, "vendor": v, "camera_key": camera_key, "ip": row.ip, "source": source,
        "in_camera_count": len(actual), "should_have_count": len(desired),
        "matched_count": len(matched),
        "missing_from_camera": missing,   # ควรมีแต่ยังไม่มี
        "extra_in_camera": extra,          # มีอยู่แต่ไม่ควรมีแล้ว (รอบถัดไปจะถอด)
        "matched_sample": matched[:20],
    }


# ====================================================================
# ข้อมูลตั้งค่ากล้องสำหรับ UI (push URL / ขั้นตอน / badge)
# ====================================================================
def push_info(camera_key: str, server_base_url: str) -> dict:
    v = current_vendor()
    info = vendor_info(v)
    base = (server_base_url or "").rstrip("/")
    suffix = info["push_url_suffix"]
    if info["push_url_per_camera"]:
        url = f"{base}{suffix}{camera_key}"
    else:
        url = f"{base}{suffix}"
    return {
        "vendor": v,
        "badge": f"📡 {info['short']} — {info['protocol']}",
        "url": url,
        "steps": info["setup_steps"],
    }
