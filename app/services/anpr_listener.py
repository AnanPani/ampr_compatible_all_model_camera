"""
ANPR Event Dispatcher
=====================
หัวใจของ pipeline (camera-agnostic):
  ANPR event (dict) + JPEG  ->  save snapshot + save DB + auto-open gate + broadcast WS

ไฟล์นี้ "ไม่รู้จักยี่ห้อกล้อง" เลย — รับ event ที่ push handler ของแต่ละยี่ห้อ
(app/routers/dahua_push.py | excelsoo_push.py | hikvision_push.py) แปลงเป็น dict กลาง
แล้วเรียก dispatch_event() ครั้งเดียว ทุกอย่างที่ต่างกันตามยี่ห้อ (client ที่ใช้สั่งไม้กั้น,
trust list, ป้าย LED) ถูกเลือกผ่าน app/services/camera_vendor.py ตามค่าที่ admin ตั้งไว้
"""
from __future__ import annotations

import asyncio
import io
import logging
import uuid
from datetime import datetime
from pathlib import Path

try:
    from PIL import Image  # บีบ JPEG ให้ ≤ MAX_JPEG_BYTES
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

from app.config import (
    CAMERA_DIRECTION,
    CAMERA_VEHICLE_TYPE,
    SNAPSHOT_DIR,
)
from app.database import SessionLocal
from app.models import AnprEvent, PlateList, SystemSetting
from app.services import camera_vendor
from app.services.membership import get_payment_status, is_enforceable_overdue
from app.services.ws_manager import ws_manager

# ขนาดสูงสุดของไฟล์ snapshot (300KB ตาม requirements)
MAX_JPEG_BYTES = 300 * 1024

logger = logging.getLogger(__name__)


# ============================================================
def _within_lot_hours() -> bool:
    """True ถ้าตอนนี้อยู่ในเวลาทำการลานจอด (ข้อ 9) — ใช้คุมการเปิดไม้กั้นอัตโนมัติ
    ถ้าไม่ได้เปิดจำกัดเวลา (lot_hours_enabled != 1) → True เสมอ
    """
    with SessionLocal() as db:
        def g(k, d):
            row = db.query(SystemSetting).filter(SystemSetting.key == k).first()
            return row.value if row and row.value else d

        if g("lot_hours_enabled", "0") != "1":
            return True
        try:
            o = g("lot_open_time", "06:00")
            c = g("lot_close_time", "22:00")
            now = datetime.now().strftime("%H:%M")
            if o == c:
                return True
            if o < c:
                return o <= now < c
            return now >= o or now < c   # ข้ามคืน เช่น 22:00–06:00
        except Exception:
            return True


def _check_plate_status(
    license_plate: str,
) -> tuple[str, str | None, str | None, str | None, str | None]:
    """คืน (list_status, member_level, owner_name, room, vehicle_type)
    member_level = vip/member/visitor หรือ None ถ้าไม่อยู่ในลิสต์ ; owner/room ใช้โชว์ VIP/Member flash
    vehicle_type = ประเภทรถที่ "ลงทะเบียนไว้กับทะเบียนนี้" (car/motorcycle) หรือ None ถ้าไม่ได้ตั้งไว้
    — ใช้แทนการเดาจากเลนกล้อง เพราะบางไซต์ (เช่น สาธุประดิษฐ์) กล้องเข้า/ออกใช้ร่วมกันทั้งรถยนต์+มอไซค์

    member ที่ค้างชำระรายเดือน → downgrade เป็น visitor (ตรรกะเดียวกับ cashier._member_level)
    กันไม่ให้ frontend ข้าม popup ค่าจอดให้สมาชิกที่ยังไม่จ่ายไปเรื่อยๆ
    """
    if not license_plate:
        return "unknown", None, None, None, None
    with SessionLocal() as db:
        row = db.query(PlateList).filter(
            PlateList.license_plate == license_plate
        ).first()
        if not row:
            # กล้องอาจอ่านช่องว่าง/ขีดมาไม่ตรงเป๊ะกับที่ลงทะเบียนไว้ (เช่น "1กข 2345" vs
            # "1กข2345") — ลอง fallback เทียบแบบ normalize เฉพาะกลุ่ม VIP/Member ก่อนฟันธงว่า
            # เป็นรถนอก กันสมาชิกที่ลงทะเบียนถูกต้องแล้วถูกคิดเงิน/เด้ง popup ผิดพลาด
            from app.services.plate_match import find_member_plate_fallback
            row = find_member_plate_fallback(db, license_plate)
        if not row:
            return "unknown", None, None, None, None
        status = "allowed" if row.list_type == "allow" else "blocked"
        owner = row.owner_name or (row.member.full_name if row.member else None)
        room = row.member.room if row.member else None
        level = row.member_type or "visitor"
        if level == "member" and row.member_id and row.member:
            if is_enforceable_overdue(get_payment_status(db, row.member)):
                level = "visitor"
        return status, level, owner, room, row.vehicle_type


def _compress_jpeg(content: bytes, max_bytes: int = MAX_JPEG_BYTES) -> bytes:
    """ลดคุณภาพ/ขนาด JPEG ให้ ≤ max_bytes (300KB)"""
    if len(content) <= max_bytes or not HAS_PIL:
        return content
    try:
        img = Image.open(io.BytesIO(content))
        if img.mode != "RGB":
            img = img.convert("RGB")
        # ลด quality ก่อน ถ้ายังเกินค่อย downscale
        for quality in (85, 75, 65, 55, 45, 35):
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            if buf.tell() <= max_bytes:
                return buf.getvalue()
        # ยังเกิน → ลดความกว้างลงครึ่ง แล้ว save ที่ quality 60
        w, h = img.size
        img = img.resize((w // 2, h // 2))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=60, optimize=True)
        return buf.getvalue()
    except Exception as e:
        logger.warning("JPEG compress failed: %s", e)
        return content


def _save_jpeg(content: bytes, prefix: str) -> str | None:
    if not content or len(content) < 100 or not content.startswith(b"\xff\xd8"):
        return None
    content = _compress_jpeg(content)
    fname = f"{prefix}_{uuid.uuid4().hex[:8]}.jpg"
    (Path(SNAPSHOT_DIR) / fname).write_bytes(content)
    return f"/static/snapshots/{fname}"


# ============================================================
# Dispatch — เรียกจาก excelsoo_push (HTTP push webhook)
# ============================================================
def dispatch_event(camera_key, cfg, event, jpeg, loop, plate_jpeg=None, force_open=None,
                   manual=False):
    """Public wrapper: ใช้จาก Excelsoo Mode 5 push handler — คืน event id

    force_open: None = ตัดสินเปิดไม้กั้นตามปกติ (allow-list + เวลาทำการ),
                True/False = บังคับเปิด/ไม่เปิด (ใช้ตอน "แตะบัตร" ตรวจทะเบียน-สมาชิกแล้ว)
    manual:     True = เหตุการณ์มาจาก รปภ. (กรอกเอง/แตะบัตร) -> ฝั่ง UI จะ "ไม่เด้ง modal
                อัตโนมัติ" (กล้องอ่านป้ายรถยนต์ปกติยังเด้งเหมือนเดิม)
    """
    return _dispatch(camera_key, cfg, event, jpeg, loop, plate_jpeg=plate_jpeg,
                     force_open=force_open, manual=manual)


def _dispatch(camera_key, cfg, event, jpeg, loop, plate_jpeg=None, force_open=None,
              manual=False):
    plate = (event.get("license_plate") or "").strip()
    if not plate:
        logger.info("[%s] dispatch skipped — no licensePlate in event (raw_keys=%s)",
                    camera_key, list(event.keys()))
        return

    status, member_level, owner_name, room, registered_vtype = _check_plate_status(plate)

    # ทิศทาง (in/out) อิงจาก camera_key เสมอ — เพราะ admin เป็นคน config ว่ากล้องตัวนี้อยู่ทางเข้า/ออก
    # field "direction" ของกล้อง (Obverse/Reverse) = ทิศการเคลื่อนที่ของรถ ไม่ใช่ทิศ gate
    # ต้องรู้ "ก่อน" ตัดสินใจเปิดไม้กั้น เพราะกฎขาเข้า/ขาออกไม่เหมือนกัน (ดูด้านล่าง)
    direction = CAMERA_DIRECTION.get(camera_key) or event.get("direction")

    # ---- เปิดไม้กั้นก่อนเป็นอันดับแรก (ก่อนบีบอัดรูป/เขียน DB) ----
    # แก้ปัญหา "relay หน่วง": เดิมยิงคำสั่งเปิดไม้กั้นหลังบีบอัด JPEG (วน re-encode ได้หลายรอบ
    # กว่าจะได้ ≤300KB) + คอมมิต DB ก่อน ทำให้กว่าไม้กั้นจะได้รับคำสั่งช้าไปถึงหลายร้อย ms
    # ทั้งที่ไม่มีอะไรในสองงานนั้นเกี่ยวข้องกับการตัดสินใจเปิดไม้กั้นเลย — ย้ายมาเปิดก่อน
    # ตรงนี้เพื่อให้รถผ่านได้เร็วที่สุด ส่วนบันทึกภาพ/DB ตามมาทีหลังได้ไม่กระทบผู้ใช้งานหน้างาน
    if force_open is not None:
        should_open = bool(force_open)
    else:
        should_open = (status == "allowed" and cfg.get("auto_open_allowed", True)
                       and _within_lot_hours())
        # ---- กฎขาออก: ห้ามเปิดไม้กั้นอัตโนมัติให้รถที่ยังต้องจ่ายค่าจอด ----
        # เดิมเช็คแค่ "ทะเบียนอยู่ใน allow list" → รถ visitor (หรือสมาชิกที่ค้างชำระ ซึ่งถูก
        # downgrade เป็น visitor ไปแล้ว) ที่ถูกเพิ่มเข้า list เพื่อให้เข้าลานได้ ก็จะ "ออกได้ฟรี"
        # ทันทีที่กล้องขาออกอ่านป้าย ทั้งที่ระบบคิดค่าจอดไว้แล้ว — ตรงกับอาการที่เจอกับกล้อง
        # Dahua (รถที่ยังไม่จ่าย/ไม่มีสิทธิ์ แต่ไม้กั้นเปิดให้ออกเอง ทั้งที่มีจำนวนเงินแสดงอยู่)
        #
        # ขาออกจึงเปิดอัตโนมัติเฉพาะรถที่ "ไม่ต้องจ่าย" จริง ๆ เท่านั้น:
        #   - vip                        → ผ่านฟรี
        #   - member ที่ไม่ค้างชำระ      → ผ่านฟรี (ถ้าค้าง ถูก downgrade เป็น visitor แล้ว)
        # รถอื่น (visitor / unknown / blocked / ค้างชำระ) ต้องให้แคชเชียร์กด "เก็บเงิน" ก่อน
        # แล้วระบบจึงสั่งเปิดไม้กั้นตาม flow เดิม (ดู app/routers/cashier.py + exitOpenGate ใน app.js)
        if should_open and direction == "out" and member_level not in ("vip", "member"):
            should_open = False
            logger.info("[%s] ขาออก %s ยังต้องจ่ายค่าจอด (level=%s) — ไม่เปิดไม้กั้นอัตโนมัติ "
                        "รอแคชเชียร์เก็บเงิน", camera_key, plate, member_level or "unknown")

    # ถ้าทะเบียนนี้ถูก sync ขึ้นไปเก็บในตัวกล้องแล้ว = กล้องเปิดไม้กั้นเองไปแล้วตอนเห็นป้าย
    # server ไม่ต้องยิงคำสั่งเปิดซ้ำ (แค่บันทึก event ลง DB) — กันปัญหา "relay ทำงาน 2 ครั้ง"
    # ที่กล้องเปิดตอน t=0 แล้ว server ยิงซ้ำตอน t≈5-7 วิ (ตอนที่รถผ่านไม้กั้นไปแล้ว → ไม้กั้นค้าง)
    # ข้อยกเว้น: ถ้าเป็น force_open (แตะบัตร/กรอกมือของ รปภ.) ยังต้องยิงเพราะทะเบียนพวกนี้
    # ไม่ได้มาจาก trust list — กล้องไม่รู้จัก ไม่ได้เปิดให้อัตโนมัติ
    # (ยี่ห้อไหนเปิดเองได้/วิธี sync ต่างกัน ดู app/services/camera_vendor.py — Excelsoo เปิดเอง
    #  ไม่ได้เพราะเป็น push-only ระบบจึงตอบ gpio_data ตอน push ทุกครั้ง)
    vendor = camera_vendor.current_vendor()
    gate_opened_by_camera = (
        force_open is None and should_open
        and camera_vendor.is_plate_in_trust_list(camera_key, plate)
    )

    gate_opened = False
    if gate_opened_by_camera:
        gate_opened = True   # กล้องเปิดเองไปแล้ว บันทึกว่าเปิดแล้ว
        logger.info("[%s] เปิดไม้กั้นให้ %s (กล้องเปิดเองจาก trust list/%s — server ไม่ยิงซ้ำ)",
                    camera_key, plate, vendor)
    elif should_open:
        if not camera_vendor.barrier_enabled():
            # admin ปิด "ไม้กั้น" ไว้ในหน้า Settings — บันทึกเหตุการณ์/popup คิดเงินตามปกติ
            # แต่ไม่สั่งเปิดไม้กั้น (เช่น ช่วงที่ซ่อมไม้กั้น หรือใช้ระบบเป็นตัวบันทึกอย่างเดียว)
            logger.info("[%s] ไม้กั้นปิดใช้งานอยู่ (Settings) — ไม่สั่งเปิดให้ %s",
                        camera_key, plate)
        else:
            try:
                cl = camera_vendor.make_client(cfg)
                cl.control_barrier("on", cfg.get("barrier_gate_num", 1))
                gate_opened = True
                logger.info("[%s] เปิดไม้กั้นให้ %s%s (%s)", camera_key, plate,
                            " (แตะบัตร)" if force_open else " (auto)", vendor)
            except Exception as e:
                logger.error("[%s] Failed to open gate (%s): %s", camera_key, vendor, e)
    elif force_open is None and status == "allowed" and cfg.get("auto_open_allowed", True):
        logger.info("[%s] นอกเวลาทำการลานจอด — ไม่เปิดไม้กั้นอัตโนมัติให้ %s", camera_key, plate)

    snapshot_path = _save_jpeg(jpeg, f"{camera_key}_scene")
    # ภาพ close-up ป้าย (CutoutPic) — เก็บแยกเพื่อโชว์คู่กับภาพรถ
    plate_image_path = _save_jpeg(plate_jpeg, f"{camera_key}_plate") if plate_jpeg else None

    # ใช้เวลาของ "เครื่อง server" เป็นเวลาเหตุการณ์เสมอ — ตรงกับนาฬิกาคอมพอดี
    # (ไม่อิงเวลากล้อง start_time เพราะนาฬิกากล้องมักตั้งคลาดเคลื่อน เคยเพี้ยน 1 ชม.)
    # push มาถึง server แทบจะทันทีหลังถ่าย เวลาจึงใกล้เคียงเวลาถ่ายจริง
    # เวลาที่กล้องส่งมายังเก็บไว้ใน raw_xml ไว้อ้างอิง
    ev_time = datetime.now()

    confidence = None
    if event.get("confidence"):
        try:
            confidence = int(event["confidence"])
        except (TypeError, ValueError):
            pass
    lane = None
    if event.get("lane"):
        try:
            lane = int(event["lane"])
        except (TypeError, ValueError):
            pass

    # (direction คำนวณไว้แล้วตอนต้นฟังก์ชัน — ใช้ทั้งตัดสินเปิดไม้กั้นและยิงป้าย LED)
    # ลำดับการตัดสิน vehicle_type (สูง -> ต่ำ):
    # 1) "vehicle_type" ที่คนยืนยันมากับ event ตรง ๆ (งาน รปภ. แตะบัตร/กรอกมือมอไซค์ที่ใช้
    #    กล้องรถยนต์ร่วม) — คนยืนยันแล้ว ต้องชนะทุกอย่าง
    # 2) ประเภทที่ "ลงทะเบียนไว้กับทะเบียนนี้" ใน plate_list — แม่นรองลงมา (admin ตั้งใจตั้งไว้)
    #    ไม่ขึ้นกับว่าเข้ากล้องเลนไหน
    # 3) "detected_vehicle_type" ที่กล้อง AI ตรวจจับเองจากภาพ (Hikvision ANPR VehicleType)
    #    — สำคัญกับรถที่ "ไม่ได้ลงทะเบียน" (ผู้มาติดต่อ) ซึ่งไม่มีข้อมูลใน plate_list ให้เช็ค
    #    ไม่งั้นจะตกไปเดาจากเลนกล้องอย่างเดียว (ข้อ 4) ซึ่งผิดได้ถ้ามอไซค์วิ่งผ่านเลนรถยนต์ร่วม
    # 4) เดาจากเลนกล้อง (fallback สุดท้าย — ใช้เมื่อกล้องไม่ได้ส่ง vehicleType มาด้วย)
    vehicle_type = (event.get("vehicle_type") or registered_vtype
                     or event.get("detected_vehicle_type")
                     or CAMERA_VEHICLE_TYPE.get(camera_key))

    # ---- ป้าย LED ในตัวกล้อง — เฉพาะสถานการณ์ที่รู้ผลได้ทันที ณ จุดนี้ (ไม่ต้องรอแคชเชียร์) ----
    # ป้าย LED เป็นความสามารถเฉพาะกล้อง Hikvision (ยี่ห้ออื่นไม่มีจอในตัว) — ยิงเฉพาะตอน
    # admin เลือกยี่ห้อ Hikvision อยู่ ไม่งั้นข้อความจะไปค้างอยู่ในคิวของกล้องยี่ห้ออื่น
    # scene แยกตาม (รู้จัก/ไม่รู้จัก) x (เข้า/ออก) เพราะจอเข้ากับจอออกเป็นคนละตัวกันจริง ๆ ข้อความ
    # จึงพูดคนละอย่างได้ (เข้า="ยินดีต้อนรับ" ออก="ขอบคุณ") — ดู hikvision_led.py::SCENES
    # ขาออกแบบมีค่าจอด (จ่ายเงินจริง) ไม่ยิงจากที่นี่ เพราะยอดเงินรู้หลัง cashier กด "เก็บเงิน"
    # เท่านั้น (ดู app/routers/cashier.py::collect) — ทำใน thread แยกเสมอ ไม่บล็อกไม้กั้น/DB
    if vendor == camera_vendor.VENDOR_HIKVISION:
        from app.services.hikvision_led import trigger_scene_async
        led_scene = None
        if direction == "in":
            if status == "allowed" and member_level in ("vip", "member"):
                led_scene = "registered_in"
            else:
                led_scene = "temporary_in"   # visitor หรือ blocked — กล้องแยกไม่ออกอยู่แล้ว
        elif direction == "out" and status == "allowed" and member_level in ("vip", "member"):
            led_scene = "registered_out"   # VIP/Member ขาออกไม่ผ่านแคชเชียร์ (ดู requirement #1)
        if led_scene:
            trigger_scene_async(cfg, led_scene, {
                "plate": plate, "owner": owner_name or "", "room": room or "",
            })

    with SessionLocal() as db:
        row = AnprEvent(
            camera_key=camera_key,
            camera_name=cfg["name"],
            camera_ip=cfg["ip"],
            license_plate=plate,
            plate_color=event.get("plate_color"),
            direction=direction,
            confidence=confidence,
            lane=lane,
            country=event.get("country"),
            vehicle_type=vehicle_type,
            event_time=ev_time,
            snapshot_path=snapshot_path,
            plate_image_path=plate_image_path,
            raw_xml=event.get("raw_xml"),
            list_status=status,
            gate_opened=gate_opened,   # ตัดสินใจ + สั่งเปิดไปแล้วก่อนหน้านี้ (ดูด้านบน)
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        ev_id = row.id

    payload = {
        "type": "anpr_event",
        "data": {
            "id": ev_id,
            "camera_key": camera_key,
            "camera_name": cfg["name"],
            "license_plate": plate,
            "plate_color": event.get("plate_color"),
            "direction": direction,
            "vehicle_type": vehicle_type,
            "confidence": confidence,
            "lane": lane,
            "event_time": ev_time.isoformat(),
            "snapshot_path": snapshot_path,
            "plate_image_path": plate_image_path,
            "list_status": status,
            "member_level": member_level,   # vip/member/visitor — ใช้กันเด้ง popup ให้ VIP
            "owner_name": owner_name,       # ใช้โชว์ VIP flash (เจ้าของ/ห้อง)
            "room": room,
            "gate_opened": gate_opened,
            "manual": manual,   # True = งาน รปภ. -> UI ไม่เด้ง modal อัตโนมัติ
        },
    }
    if loop is not None:
        asyncio.run_coroutine_threadsafe(ws_manager.broadcast(payload), loop)
    cam_raw_dir = event.get("direction")
    logger.info(
        "[%s] ANPR event: plate=%s status=%s direction=%s vehicle=%s%s",
        camera_key, plate, status, direction, vehicle_type,
        f" (camera_raw_direction={cam_raw_dir})" if cam_raw_dir else "",
    )
    return ev_id
