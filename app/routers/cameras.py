"""
Camera & Barrier Gate API
=========================
- /api/cameras (GET)               -> รายการกล้องพร้อม online status (ทุก user ที่ login เห็นได้)
- /api/cameras/{key}/snapshot      -> ภาพสด
- /api/cameras/barrier (POST)      -> สั่งไม้กั้น
- /api/cameras/config (GET/PUT)    -> CRUD camera config (admin only)
"""
import json as _json
import logging
import os
import threading
import time
from datetime import datetime
from fastapi import APIRouter, Body, Depends, HTTPException, Response, Query
from sqlalchemy.orm import Session

from app.config import get_camera_cfg
from app.database import get_db
from app.models import CameraConfig, Member, PlateList, SystemSetting, User
from app.schemas import (
    BarrierControl, CardTapIn, CameraStatus, CameraConfigIn, CameraConfigOut,
    ManualEntryIn, McKeycardIn,
)
from app.services import camera_vendor
from app.services.anpr_listener import dispatch_event
from app.services.auth import get_current_user, require_admin
from app.services.listener_manager import listener_manager

# จำทิศล่าสุดต่อบัตร (เครื่องอ่านในป้อมตัวเดียวใช้ทั้งเข้า-ออก) -> เดาทิศถัดไปให้แคชเชียร์
_mc_card_last_dir: dict[str, str] = {}


def _latest_frame(cfg: dict) -> bytes:
    """ดึงภาพสดของกล้องนี้ไว้แนบเป็นภาพของเหตุการณ์ manual — ใช้ client ของยี่ห้อที่เลือก
    (Dahua/Hikvision ดึงสดได้, Excelsoo เป็น push-only จึงได้เฟรมล่าสุดที่กล้อง push มา)
    """
    try:
        return camera_vendor.make_client(cfg).get_snapshot()
    except Exception:
        return camera_vendor.get_last_frame(cfg["ip"]) or b""

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/cameras", tags=["cameras"])

# ===== snapshot cache (per camera IP) =====
# กันกรณีมีหลาย camera_key ชี้ IP เดียวกัน (เทสด้วยกล้องตัวเดียว) — กล้องจริง
# รับ snapshot request ซ้อนไม่ไหว จะคืน 500 ถ้าเรียกพร้อมกัน
_SNAP_TTL = 1.0           # วินาที — ใช้รูปแคชภายในเวลานี้ (สั้นลงเพื่อภาพสด RTSP)
_snap_cache: dict[str, tuple[float, bytes]] = {}
_snap_locks: dict[str, threading.Lock] = {}
_snap_locks_guard = threading.Lock()


def _get_snap_lock(key: str) -> threading.Lock:
    with _snap_locks_guard:
        lk = _snap_locks.get(key)
        if lk is None:
            lk = threading.Lock()
            _snap_locks[key] = lk
        return lk


def _get_client(camera_key: str):
    cfg = get_camera_cfg(camera_key)
    if not cfg:
        raise HTTPException(404, f"Unknown camera key: {camera_key}")
    if not cfg.get("enabled", True):
        raise HTTPException(400, f"กล้อง {camera_key} ปิดอยู่")
    return camera_vendor.make_client(cfg)


@router.get("", response_model=list[CameraStatus])
def list_cameras(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """รายการกล้องที่ enabled พร้อมสถานะ online (ทุก role ใช้ได้)

    ping กล้องทุกตัว "พร้อมกัน" (คนละเธรด) — เดิม ping เรียงตัว กล้องที่ต่อไม่ติดจะกินเวลา
    timeout ทีละ 3-6 วิ ทำให้หน้า dashboard รอเป็นสิบ ๆ วินาทีเมื่อมีกล้อง offline
    """
    import concurrent.futures

    rows = db.query(CameraConfig).filter(CameraConfig.enabled == True).all()  # noqa: E712

    def _ping(cfg) -> tuple[CameraConfig, bool]:
        try:
            client = camera_vendor.make_client({
                "ip": cfg.ip, "port": cfg.port,
                "username": cfg.username, "password": cfg.password,
                "channel": cfg.channel, "rtsp_url": cfg.rtsp_url,
            })
            return cfg, bool(client.ping())
        except Exception as e:  # noqa: BLE001
            logger.debug("ping %s failed: %s", cfg.key, e)
            return cfg, False

    if rows:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(rows))) as pool:
            pings = dict((cfg.key, ok) for cfg, ok in pool.map(_ping, rows))
    else:
        pings = {}

    return [
        CameraStatus(
            key=cfg.key, name=cfg.name, ip=cfg.ip, model=cfg.model,
            online=pings.get(cfg.key, False), enabled=cfg.enabled,
            detection_mode=getattr(cfg, "detection_mode", "pull") or "pull",
        )
        for cfg in rows
    ]


@router.get("/push-diagnostics")
def push_diagnostics(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """ตรวจว่า event จากกล้องส่งเข้ามาถึง server หรือยัง — ใช้แก้เคส "รถวิ่งแล้วไม่มีทะเบียน"

    คืน: ยี่ห้อที่เลือก, พอร์ตที่รันจริง vs ที่บันทึกไว้, Push URL ต่อกล้อง,
         push ล่าสุด/ทะเบียนล่าสุดต่อ IP, และจำนวน push ที่ถูกปฏิเสธเพราะยี่ห้อไม่ตรง
    """
    from datetime import datetime as _dt

    def _setting(key: str, default: str = "") -> str:
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        return (row.value if row and row.value else "") or default

    rows = db.query(CameraConfig).order_by(CameraConfig.key).all()
    stats = camera_vendor.push_stats()

    runtime_port = (os.getenv("ANPR_RUNTIME_PORT") or "").strip()
    stored_port = _setting("server_port", "")
    server_ip = _setting("server_ip", "") or camera_vendor.lan_ip()
    port = runtime_port or stored_port or "8000"
    base = f"http://{server_ip}:{port}"

    now = _dt.now()
    cameras = []
    for cam in rows:
        st = stats.get(cam.ip) or {}
        last_at = st.get("last_at")
        secs = None
        if last_at:
            try:
                secs = round((now - _dt.fromisoformat(last_at)).total_seconds(), 1)
            except ValueError:
                secs = None
        rejected = int(st.get("rejected", 0))
        cameras.append({
            "key": cam.key, "name": cam.name, "ip": cam.ip, "enabled": cam.enabled,
            "push_url": camera_vendor.push_info(cam.key, base)["url"],
            "push_count": int(st.get("count", 0)),
            "last_push_at": last_at,
            "seconds_since_last_push": secs,
            "last_path": st.get("last_path"),
            "last_plate": st.get("plate"),
            "last_plate_at": st.get("plate_at"),
            "rejected": rejected,
        })

    # push ที่เข้ามาแต่ต้นทางไม่ตรงกับกล้องตัวไหน (เช่น ผ่าน NAT / ยิงทดสอบในเครื่อง)
    known_ips = {c.ip for c in rows}
    other_sources = {
        ip: st for ip, st in stats.items() if ip not in known_ips and int(st.get("count", 0)) > 0
    }
    rejected_total = sum(int(st.get("rejected", 0)) for st in stats.values())
    # เตือนเฉพาะ "การถูกปฏิเสธที่ยังไม่ถูกแก้" = เกิดหลังการรับ push ที่สำเร็จครั้งล่าสุด
    # (และไม่เก่าเกิน 10 นาที) — กันข้อความค้างหลังสลับยี่ห้อถูกต้องแล้ว
    last_ok = None
    for st in stats.values():
        if st.get("ok_at"):
            try:
                ts = _dt.fromisoformat(st["ok_at"])
                if last_ok is None or ts > last_ok:
                    last_ok = ts
            except ValueError:
                pass
    rejected_recent = 0
    for st in stats.values():
        ts = st.get("rejected_at")
        if not ts or not int(st.get("rejected", 0)):
            continue
        try:
            rt = _dt.fromisoformat(ts)
        except ValueError:
            continue
        if (now - rt).total_seconds() > 600:
            continue
        if last_ok is not None and rt <= last_ok:
            continue
        rejected_recent += int(st.get("rejected", 0))

    vendor = camera_vendor.current_vendor()
    if rejected_recent:
        hint = (f"มี push เข้ามาแต่ถูกปฏิเสธ {rejected_recent} ครั้ง (ล่าสุด) เพราะยี่ห้อที่ระบบเลือกคือ "
                f"'{vendor}' — ไปที่หัวข้อ 🧩 ชุดอุปกรณ์ แล้วเลือกให้ตรงกับกล้อง")
    elif not any(c["push_count"] or c["last_push_at"] for c in cameras) and not other_sources:
        hint = ("ยังไม่เคยได้รับ push จากกล้องเลย — ตรวจ (1) URL/พอร์ตในหน้าเว็บกล้องต้องเป็น "
                f"{base} (2) Windows Firewall อนุญาต inbound TCP {port} "
                "(3) กล้องกับ server ต้อง ping ถึงกัน")
    elif not any(c["last_push_at"] for c in cameras):
        hint = ("มี request เข้ามาแต่ไม่มีกล้องตัวไหน matched IP — ตรวจ IP ของกล้องในหน้า "
                "'ตั้งค่ากล้อง' ให้ตรงกับ IP จริง หรือดูรายการ other_sources")
    else:
        hint = ("ได้รับ push จากกล้องแล้ว — ถ้ายังไม่มีทะเบียน ให้ดูคอลัมน์ "
                "'ทะเบียนล่าสุด' / 'push ล่าสุด' ของแต่ละตัว")

    return {
        "vendor": vendor,
        "vendor_label": camera_vendor.vendor_info()["label"],
        "runtime_port": int(runtime_port) if runtime_port.isdigit() else None,
        "stored_server_port": int(stored_port) if stored_port.isdigit() else None,
        "server_ip_setting": _setting("server_ip", ""),
        "lan_ip": camera_vendor.lan_ip(),
        "base_url": base,
        "cameras": cameras,
        "other_sources": other_sources,
        "rejected_total": rejected_total,
        "rejected_recent": rejected_recent,
        "hint": hint,
    }


@router.get("/{camera_key}/snapshot")
def get_snapshot(camera_key: str, _: User = Depends(get_current_user)):
    """ดึงภาพสด JPEG (cache ต่อ IP — รองรับ camera_key หลายตัวที่ชี้ IP เดียว)"""
    cfg = get_camera_cfg(camera_key)
    if not cfg:
        raise HTTPException(404, f"Unknown camera key: {camera_key}")
    if not cfg.get("enabled", True):
        raise HTTPException(400, f"กล้อง {camera_key} ปิดอยู่")

    cache_key = f"{cfg['ip']}:{cfg['port']}"
    now = time.time()

    # 1) hit cache?
    cached = _snap_cache.get(cache_key)
    if cached and (now - cached[0]) < _SNAP_TTL:
        return Response(content=cached[1], media_type="image/jpeg")

    # 2) miss → fetch ใหม่ (ล็อกต่อ IP กัน 2 request ยิงพร้อมกัน)
    lock = _get_snap_lock(cache_key)
    with lock:
        # double-check หลังได้ lock — เผื่อ request ก่อนหน้าเพิ่ง refresh
        cached = _snap_cache.get(cache_key)
        if cached and (time.time() - cached[0]) < _SNAP_TTL:
            return Response(content=cached[1], media_type="image/jpeg")

        client = camera_vendor.make_client(cfg)
        try:
            jpeg = client.get_snapshot()
        except Exception as e:
            logger.exception("snapshot failed")
            # ถ้ามี cache เก่า (เกิน TTL) → ใช้ไปก่อน ดีกว่า 502
            if cached:
                return Response(content=cached[1], media_type="image/jpeg")
            raise HTTPException(502, f"Cannot reach camera: {e}")

        _snap_cache[cache_key] = (time.time(), jpeg)
        return Response(content=jpeg, media_type="image/jpeg")


# ============================================================
# DEV: สลับ role (entry/exit) สำหรับเทสด้วยกล้องตัวเดียว
# - ไม่มี auth (ใช้ภายใน LAN เท่านั้น)
# - ตั้ง enabled=True ฝั่งที่เลือก + enabled=False อีกฝั่ง
# - reload listener ทันที
# ============================================================
@router.post("/dev/swap-role/{role}")
def dev_swap_role(role: str, db: Session = Depends(get_db)):
    """สลับเปิด car_entry หรือ car_exit (อีกฝั่งจะถูกปิด)
    role: 'entry' | 'exit'
    """
    role = (role or "").strip().lower()
    mapping = {"entry": "car_entry", "exit": "car_exit"}
    if role not in mapping:
        raise HTTPException(400, "role ต้องเป็น 'entry' หรือ 'exit'")

    active_key = mapping[role]
    other_key = "car_exit" if active_key == "car_entry" else "car_entry"

    rows = db.query(CameraConfig).filter(
        CameraConfig.key.in_([active_key, other_key])
    ).all()

    changed = {}
    for r in rows:
        new_val = (r.key == active_key)
        if r.enabled != new_val:
            r.enabled = new_val
            changed[r.key] = new_val
    db.commit()

    # restart listener ทั้งสอง key
    for k in (active_key, other_key):
        try:
            listener_manager.reload_camera(k)
        except Exception as e:
            logger.warning("reload_camera(%s) failed: %s", k, e)

    logger.info("DEV swap-role: active=%s, other=%s, changes=%s",
                active_key, other_key, changed)
    return {
        "ok": True,
        "active": active_key,
        "disabled": other_key,
        "changed": changed,
    }


@router.post("/card-tap")
def card_tap(
    payload: CardTapIn,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """แตะบัตร ZKTeco CR20E ที่เลนมอเตอร์ไซค์ -> เปิดไม้กั้น + ถ่ายภาพเก็บเป็น log
    (เลนมอเตอร์ไซค์ไม่ตรวจป้าย เพราะมุมกล้องมักไม่ติดป้าย)

    พฤติกรรมขึ้นกับยี่ห้อที่เลือก (Settings → ยี่ห้อกล้อง):
      - Dahua / Hikvision: ดึงภาพสดได้ (pull) → เปิดไม้กั้น + ถ่ายภาพทันทีในคำขอเดียว
      - Excelsoo: กล้องเป็น push-only ดึงภาพไม่ได้ → ฝากคำสั่งเปิดไม้กั้น + สั่งกล้องถ่าย
        ("soft trigger") ไว้ใน response ของ push รอบถัดไป แล้วรอผลถ่ายกลับมาเป็น event
    """
    card_no = payload.card_no.strip()
    if not card_no:
        raise HTTPException(400, "ไม่มีเลขบัตร")

    cfg = get_camera_cfg(payload.camera_key)
    if not cfg:
        raise HTTPException(404, f"Unknown camera key: {payload.camera_key}")
    if not cfg.get("enabled", True):
        raise HTTPException(400, f"กล้อง {payload.camera_key} ปิดอยู่")

    member = db.query(Member).filter(Member.card_no == card_no).first()
    if not member:
        logger.info("[card-tap] unknown card %s at %s", card_no, payload.camera_key)
        return {"ok": False, "reason": "unknown_card",
                "message": "ไม่พบบัตรนี้ในระบบสมาชิก"}
    if not member.is_active or member.list_type == "block":
        return {"ok": False, "reason": "inactive", "member": member.full_name,
                "message": f"สมาชิก {member.full_name} ถูกระงับสิทธิ์"}

    plates = [
        p.license_plate
        for p in db.query(PlateList).filter(PlateList.member_id == member.id).all()
    ]
    if not plates:
        return {"ok": False, "reason": "no_plate", "member": member.full_name,
                "message": f"สมาชิก {member.full_name} ยังไม่มีทะเบียนรถในระบบ"}

    if camera_vendor.current_vendor() == camera_vendor.VENDOR_EXCELSOO:
        # Excelsoo: สั่งกล้องถ่าย (soft trigger) + ฝากคำสั่งเปิดไม้กั้นไว้ให้ push รอบถัดไป
        # — event/ภาพจริงจะถูกบันทึกตอนกล้อง push ผลถ่ายกลับมา (ดู excelsoo_push.py)
        from app.services.excelsoo import queue_pending_open, request_soft_trigger

        if camera_vendor.barrier_enabled():
            queue_pending_open(cfg["ip"], cfg.get("barrier_gate_num", 1))
        request_soft_trigger(cfg["ip"], {
            "card_no": card_no,
            "member_id": member.id,
            "member_name": member.full_name,
            "plates": plates,
        })
        logger.info("[card-tap] card %s -> member %s (%d plates) -> queued open+soft-trigger %s (%s)",
                    card_no, member.full_name, len(plates), payload.camera_key, cfg["ip"])
        return {
            "ok": True,
            "member": member.full_name,
            "member_code": member.code,
            "plates": plates,
            "camera_key": payload.camera_key,
            "message": f"สั่งกล้องถ่ายภาพ + เปิดไม้กั้น — {member.full_name}",
        }

    client = camera_vendor.make_client(cfg)
    if camera_vendor.barrier_enabled():
        client.control_barrier("on", cfg.get("barrier_gate_num", 1))
    snap = _latest_frame(cfg)

    raw = {"card_no": card_no, "member": member.full_name, "card_entry": True}
    event = {
        "event_type": "ANPR", "ip_address": cfg["ip"], "date_time": datetime.now().isoformat(),
        "channel_id": None, "license_plate": plates[0], "plate_color": None,
        "direction": None, "confidence": None, "lane": None, "country": None,
        "raw_xml": _json.dumps(raw, ensure_ascii=False),
    }
    loop = getattr(listener_manager, "_loop", None)
    ev_id = dispatch_event(cfg["key"], cfg, event, snap, loop, force_open=True, manual=True)

    logger.info("[card-tap] card %s -> member %s (%d plates) -> open+snap %s (%s) ev=%s",
                card_no, member.full_name, len(plates), payload.camera_key, cfg["ip"], ev_id)
    return {
        "ok": True,
        "member": member.full_name,
        "member_code": member.code,
        "plates": plates,
        "camera_key": payload.camera_key,
        "message": f"เปิดไม้กั้น + บันทึกภาพ — {member.full_name}",
    }


def _pick_gate_camera(direction: str, camera_key: str | None = None) -> dict | None:
    """เลือกกล้อง/ไม้กั้นของทิศนั้น — กล้องเข้า/ออก "ใช้ร่วมกัน" ทั้งรถยนต์+มอเตอร์ไซค์
    จึงเลือก car_entry/car_exit (กล้องจริงตัวเดียว) ก่อน, ไม่งั้น fallback mc_entry/mc_exit
    """
    if camera_key:
        cfg = get_camera_cfg(camera_key)
        if cfg and cfg.get("enabled", True):
            return cfg
    pref = ["car_entry", "mc_entry"] if direction == "in" else ["car_exit", "mc_exit"]
    for k in pref:
        cfg = get_camera_cfg(k)
        if cfg and cfg.get("enabled", True):
            return cfg
    return get_camera_cfg(pref[0])   # fallback แม้ยังไม่ enabled


@router.get("/mc-keycard/info")
def mc_keycard_info(
    card_no: str = Query(...),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """เปิด popup -> ขอข้อมูลเติมล่วงหน้า: เดาทิศ (สลับจากครั้งก่อน) + ถ้าบัตรผูกสมาชิก
    ดึงทะเบียน/ชื่อมาเติมให้
    """
    card_no = card_no.strip()
    member = db.query(Member).filter(Member.card_no == card_no).first()
    plates = []
    if member:
        plates = [p.license_plate for p in
                  db.query(PlateList).filter(PlateList.member_id == member.id).all()]
    last = _mc_card_last_dir.get(card_no)
    suggested = "out" if last == "in" else "in"   # สลับทิศจากครั้งก่อน (ครั้งแรก = เข้า)
    return {
        "card_no": card_no,
        "suggested_direction": suggested,
        "last_direction": last,
        "member_name": member.full_name if member else None,
        "plates": plates,
    }


@router.post("/mc-keycard")
def mc_keycard(
    payload: McKeycardIn,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """แคชเชียร์กดบันทึกจาก popup keycard มอเตอร์ไซค์:
    บันทึกเหตุการณ์ (เข้า/ออกตามที่เลือก) + เปิดไม้กั้นของทิศนั้น + จำทิศไว้เดาครั้งหน้า
    """
    card_no = payload.card_no.strip()
    if not card_no:
        raise HTTPException(400, "ไม่มีเลขบัตร")

    cfg = _pick_gate_camera(payload.direction, payload.camera_key)
    if not cfg:
        raise HTTPException(404, "ไม่พบกล้อง/ไม้กั้น")

    plate = (payload.license_plate or "").strip() or "—"
    raw = {"card_no": card_no, "contact": (payload.contact or "").strip(),
           "keycard": True, "manual": True}
    event = {
        "event_type": "ANPR",
        "ip_address": cfg["ip"],
        "date_time": datetime.now().isoformat(),
        "channel_id": None,
        "license_plate": plate,
        "plate_color": None,
        "direction": payload.direction,
        "vehicle_type": "motorcycle",        # บันทึกเป็นมอเตอร์ไซค์เสมอ
        "confidence": None, "lane": None, "country": None,
        "raw_xml": _json.dumps(raw, ensure_ascii=False),
    }

    # ขาเข้า -> เปิดไม้กั้นเลย ; ขาออก -> ยังไม่เปิด (ให้ไปคิดเงินที่ Exit Modal ก่อน)
    open_now = payload.direction == "in"
    loop = getattr(listener_manager, "_loop", None)
    ev_id = dispatch_event(cfg["key"], cfg, event, _latest_frame(cfg), loop,
                           force_open=open_now, manual=True)
    _mc_card_last_dir[card_no] = payload.direction

    logger.info("[mc-keycard] card %s -> %s (%s) plate=%s open=%s ev=%s",
                card_no, payload.direction, cfg["key"], plate, open_now, ev_id)
    return {"ok": True, "event_id": ev_id, "camera_key": cfg["key"],
            "camera_name": cfg["name"], "direction": payload.direction,
            "plate": plate, "need_payment": payload.direction == "out"}


@router.post("/manual-entry")
def manual_entry(
    payload: ManualEntryIn,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """กรอกทะเบียนมอเตอร์ไซค์ Manual (กล่องเขียว=เข้า / แดง=ออก) — บันทึกเหตุการณ์
    + แนบภาพจากกล้อง mc + เปิดไม้กั้น (ถ้า open_gate=True) เผื่อกล้องอ่านป้ายไม่ได้
    """
    plate = payload.license_plate.strip()
    if not plate:
        raise HTTPException(400, "กรุณากรอกทะเบียน")

    # กล้อง/ไม้กั้นใช้ร่วมกับรถยนต์ (เข้า/ออกตัวเดียว) — บันทึกประเภทเป็นมอเตอร์ไซค์
    cfg = _pick_gate_camera(payload.direction, payload.camera_key)
    if not cfg:
        raise HTTPException(404, "ไม่พบกล้อง/ไม้กั้น")

    raw = {"manual": True, "source": "manual_plate"}
    event = {
        "event_type": "ANPR",
        "ip_address": cfg["ip"],
        "date_time": datetime.now().isoformat(),
        "channel_id": None,
        "license_plate": plate,
        "plate_color": None,
        "direction": payload.direction,
        "vehicle_type": "motorcycle",
        "confidence": None, "lane": None, "country": None,
        "raw_xml": _json.dumps(raw, ensure_ascii=False),
    }
    loop = getattr(listener_manager, "_loop", None)
    # manual=True -> UI ไม่เด้ง modal อัตโนมัติ ; แนบภาพล่าสุดที่กล้องร่วม push มา
    ev_id = dispatch_event(cfg["key"], cfg, event, _latest_frame(cfg), loop,
                           force_open=payload.open_gate, manual=True)

    logger.info("[manual-entry] %s %s plate=%s open_gate=%s ev=%s",
                payload.direction, cfg["key"], plate, payload.open_gate, ev_id)
    return {"ok": True, "event_id": ev_id, "camera_key": cfg["key"],
            "camera_name": cfg["name"], "direction": payload.direction,
            "plate": plate, "gate_opened": payload.open_gate,
            "need_payment": payload.direction == "out"}


@router.post("/barrier")
def control_barrier(cmd: BarrierControl, _: User = Depends(get_current_user)):
    """ควบคุมไม้กั้น"""
    client = _get_client(cmd.camera_key)
    try:
        client.control_barrier(cmd.operation, cmd.barrier_gate_num)
    except Exception as e:
        logger.exception("barrier control failed")
        raise HTTPException(502, f"Barrier control failed: {e}")
    return {"ok": True, "camera": cmd.camera_key, "operation": cmd.operation}


# ============================================================
# Camera CRUD (admin only)
# ============================================================
@router.get("/config", response_model=list[CameraConfigOut])
def list_camera_configs(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """รายการ camera configs ทั้งหมด (รวมที่ปิดอยู่)"""
    return db.query(CameraConfig).order_by(CameraConfig.key).all()


@router.get("/config/{key}", response_model=CameraConfigOut)
def get_camera_config(
    key: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(CameraConfig).filter(CameraConfig.key == key).first()
    if not row:
        raise HTTPException(404, "Camera config not found")
    return row


@router.put("/config/{key}", response_model=CameraConfigOut)
def update_camera_config(
    key: str,
    payload: CameraConfigIn,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """แก้ไข config กล้อง + restart listener อัตโนมัติ"""
    row = db.query(CameraConfig).filter(CameraConfig.key == key).first()
    if not row:
        raise HTTPException(404, "Camera config not found")
    data = payload.model_dump()
    # model เป็นแค่ป้ายชื่อแสดงผล — ถ้าไม่ได้ส่งมา ให้ใช้รุ่นตามยี่ห้อที่เลือกอยู่
    if not (data.get("model") or "").strip():
        data["model"] = camera_vendor.vendor_info()["model"]
    for k, v in data.items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)

    # restart listener สำหรับกล้องตัวนี้ (start ใหม่ถ้า enabled, หยุดถ้า disabled)
    listener_manager.reload_camera(key)
    logger.info("Camera config updated: %s -> %s:%d (enabled=%s)",
                key, row.ip, row.port, row.enabled)
    return row


@router.post("/config/{key}/test")
def test_camera_connection(
    key: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """ทดสอบเชื่อมต่อกล้อง + บอกสาเหตุละเอียด (ให้คนหน้างานวินิจฉัยเองได้)
    ใช้ client ของยี่ห้อที่เลือกอยู่ — คำอธิบายสาเหตุจึงตรงกับโปรโตคอลจริงของกล้องนั้น
    """
    row = db.query(CameraConfig).filter(CameraConfig.key == key).first()
    if not row:
        raise HTTPException(404, "Not found")
    client = camera_vendor.make_client({
        "ip": row.ip, "port": row.port, "username": row.username,
        "password": row.password, "channel": row.channel, "rtsp_url": row.rtsp_url,
    })
    d = client.diagnose()
    return {"ok": d["online"], "ip": row.ip, "port": row.port,
            "reason": d["reason"], "vendor": camera_vendor.current_vendor()}


@router.post("/config/{key}/probe-rtsp")
def probe_camera_rtsp(
    key: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """ค้นหา RTSP URL ของกล้องอัตโนมัติ (ไล่ลอง path ยอดนิยมด้วย user/pass ปัจจุบัน)
    เจอแล้วเซฟลง config + คืนภาพตัวอย่างให้ยืนยัน — ใช้แทนการรัน CLI เอง
    """
    from app.config import SNAPSHOT_DIR
    from app.services.rtsp_probe import probe as probe_rtsp

    row = db.query(CameraConfig).filter(CameraConfig.key == key).first()
    if not row:
        raise HTTPException(404, "Not found")

    result = probe_rtsp(
        ip=row.ip, user=row.username, pwd=row.password,
        timeout=4.0, max_workers=6, save_preview_to=str(SNAPSHOT_DIR),
    )
    if result.get("ok"):
        row.rtsp_url = result["url"]
        db.commit()
        logger.info("RTSP discovered for %s: %s", key, result.get("masked_url"))
    return result


@router.post("/trust-list/sync")
def sync_trust_list_now(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Sync ทะเบียน VIP/Member ที่จ่ายแล้ว ขึ้นไปเก็บในตัวกล้องทุกตัวทันที (ปุ่มด่วน)
    ปกติระบบ sync ให้อัตโนมัติทุก ~15 นาทีอยู่แล้ว (ดู main.py lifespan) ปุ่มนี้ไว้กดตอนอยาก
    ให้สมาชิกใหม่/ที่เพิ่งจ่ายเงิน เปิดไม้กั้นได้ทันทีจากในกล้องโดยไม่ต้องรอรอบถัดไป

    วิธียีนยันขึ้นกับยี่ห้อที่เลือก (Settings → ยี่ห้อกล้อง):
      Dahua = TrafficRedList · Hikvision = VCL · Excelsoo = คิว whitelist_data (ส่งตอน heartbeat)
    """
    results = camera_vendor.sync_all(db)
    return {"ok": True, "vendor": camera_vendor.current_vendor(),
            "trust_list_enabled": camera_vendor.trust_list_enabled(),
            "results": results}


@router.get("/trust-list/dump/{camera_key}")
def dump_camera_trust_list(
    camera_key: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Debug: เทียบ "ทะเบียนที่ควรอยู่ในกล้อง" กับ "ที่กล้องมีจริง/ที่ push ไปแล้ว"
    ใช้ตอนสงสัยว่า sync ตอบสำเร็จแต่กล้องเก็บจริงไหม (วิธียืนยันขึ้นกับยี่ห้อ — ดู
    app/services/camera_vendor.py::dump_trust_list)
    """
    row = db.query(CameraConfig).filter(CameraConfig.key == camera_key).first()
    if not row:
        raise HTTPException(404, "ไม่พบกล้อง")
    return camera_vendor.dump_trust_list(db, camera_key)


@router.post("/{camera_key}/led/test")
def test_led_message(
    camera_key: str,
    payload: dict = Body(...),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """ทดสอบส่งข้อความไปป้าย LED จริง — เขียนที่ scene (sid) ที่เลือก คืน HTTP status/body
    ดิบจากกล้องให้เห็นเลย ("sid" ในตัว payload: 1=ป้ายไม่อยู่ใน whitelist กล้อง (visitor/
    blocked), 2=ไม่มีรถ (idle), 3=ป้ายอยู่ใน whitelist กล้อง (VIP/Member) — ดู
    hikvision_led.py ด้านบนสำหรับที่มาของการแบ่ง 3 scene นี้)
    """
    from app.services.hikvision_led import get_led_capabilities, set_multiscene_text

    if camera_vendor.current_vendor() != camera_vendor.VENDOR_HIKVISION:
        raise HTTPException(
            400, "ป้าย LED มีเฉพาะกล้อง Hikvision — ยี่ห้อที่เลือกอยู่คือ "
                 f"{camera_vendor.vendor_info()['label']}")

    row = db.query(CameraConfig).filter(CameraConfig.key == camera_key).first()
    if not row:
        raise HTTPException(404, "ไม่พบกล้อง")
    cfg = {"ip": row.ip, "port": row.port, "username": row.username, "password": row.password}

    message = str(payload.get("message") or "ทดสอบระบบ LED").strip()
    message2 = str(payload.get("message2") or "").strip() or None
    sid = int(payload.get("sid") or 1)
    if sid not in (1, 2, 3):
        sid = 1
    caps = get_led_capabilities(cfg, channel=row.channel or 1)
    result = set_multiscene_text(cfg, message, channel=row.channel or 1, sid=sid, message2=message2)
    return {"ok": result["ok"], "camera_key": camera_key, "ip": row.ip, "sid": sid,
            "capabilities": caps, "set_result": result}
