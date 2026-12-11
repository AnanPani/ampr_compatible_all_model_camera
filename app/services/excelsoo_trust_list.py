"""
Excelsoo Camera Whitelist Sync — เก็บทะเบียน VIP/Member (จ่ายแล้ว) ไว้ในตัวกล้องเอง
====================================================================================
เทียบเคียงฟีเจอร์ "Local Trust List" ของกล้อง Dahua ITC (sync ทะเบียนลง TrafficRedList
ผ่าน CGI recordUpdater.cgi) — แต่ **พอร์ตตรง ๆ ไม่ได้** เพราะกล้อง Excelsoo X83E เป็น
push-only ล้วน ๆ ไม่มี CGI ให้ server ยิงเข้าไปแก้ whitelist ในตัวกล้องได้ (ดู
app/services/excelsoo.py หัวไฟล์) วิธีเดียวที่โปรโตคอลรองรับคือฝากคำสั่งไปกับ
*response* ของ push ครั้งถัดไป ผ่านฟิลด์ "whitelist_data" (manual ข้อ 6.6):

  {"error_num":0,"error_str":"noerror","whitelist_data":[
    {"Action":"add","PlateNumber":"1กก2345","Type":"W",
     "Start":"2020/01/01 00:00:00","End":"2099/12/31 23:59:59"}
  ]}

manual แนะนำให้ฝากคำสั่งนี้ไปกับ "response ของ heartbeat" เท่านั้น (ไม่ใช่ response ของ
ผลอ่านป้าย) เพราะ batch operation ใช้เวลาประมวลผลในกล้องนานพอสมควร — ถ้าฝากไปกับ
ผลอ่านป้ายจะหน่วงจังหวะตอบ real-time ของกล้อง

ข้อจำกัดสำคัญที่ต้องรู้ (ต่างจาก Dahua เวอร์ชันเดิม):
  1. Excelsoo ไม่มี CGI ให้ "query กลับ" ว่าตอนนี้ในกล้องมีอะไรอยู่จริงบ้าง (Dahua มี
     recordFinder.cgi ให้ reconcile+verify ได้) เราจึงทำได้แค่ "จำว่าเราส่งอะไรไปล่าสุด"
     (best-effort cache) ไม่ใช่ตรวจสอบจากกล้องจริงเหมือนเวอร์ชัน Dahua
  2. คำสั่งจะถูกส่งก็ต่อเมื่อกล้อง push เข้ามา (heartbeat/ioinput) — ถ้ากล้อง offline
     คำสั่งจะค้างในคิวจนกว่ากล้องจะกลับมา push อีกครั้ง (ไม่ใช่ยิง CGI ทันทีแบบ Dahua)
  3. **สำคัญที่สุด**: ระบบนี้ตั้งค่ากล้องเป็นโหมด "Control by server" (ให้ server ตัดสินใจ
     เปิดไม้กั้นทุกครั้งผ่าน gpio_data ใน response ของ push — ดู excelsoo.py) การ sync
     whitelist นี้ "ไม่ทำให้กล้องเปิดไม้กั้นเองได้" เหมือนที่ Dahua trust-list ทำ (Dahua
     เปลี่ยน controlType เป็น TrafficTrustList ให้กล้องตัดสินใจเอง) เพราะสถาปัตยกรรม
     Excelsoo Mode 5 ของเราตอบ gpio_data ในการ push "ครั้งเดียวกัน" กับที่กล้องอ่านป้ายได้
     อยู่แล้ว (ดู excelsoo_push.py) จึง "ไม่มี" 2-round-trip ให้ตัด (ต่างจาก Dahua ITC
     เดิมที่ server ต้องยิง CGI แยกไปเปิดไม้กั้นหลังตัดสินใจ) — sync นี้จึงมีไว้เพื่อ
     ให้ whitelist ในตัวกล้องตรงกับ DB (ใช้กับรายงาน/ฟิลด์ is_whitelist ของกล้อง และ
     เผื่ออนาคตถ้าจะสลับโหมดกล้องเป็น "Open gate with LPR result") ไม่ได้ลดความหน่วงเพิ่ม
     ถ้าต้องการให้กล้องเปิดเองจริง ๆ โดยไม่พึ่ง server เลย ต้องเปลี่ยนโหมดกล้อง (มี
     trade-off ด้านความปลอดภัย/เวลาทำการลานจอด/บัญชีดำที่เพิ่งอัปเดต — ควรตัดสินใจแยก)
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

logger = logging.getLogger(__name__)

_PLATE_TYPE = "W"           # Whitelist (ตรงข้าม "B" = Blacklist)
_START_DEFAULT = "2000/01/01 00:00:00"
_END_DEFAULT = "2099/12/31 23:59:59"

# ---- คิวคำสั่ง whitelist ที่ค้างอยู่ ต่อ IP กล้อง — push/heartbeat รอบถัดไปจะหยิบไปแปะ ----
_lock = threading.Lock()
_pending: dict[str, list[dict]] = {}          # ip -> [{"Action":..,"PlateNumber":..,...}, ...]
_last_synced: dict[str, dict[str, str]] = {}  # ip -> {plate: owner} "ที่เราคิดว่าส่งไปแล้ว"
                                               # (best-effort — ไม่มี CGI ให้ verify จากกล้องจริง)

_SYNC_INTERVAL_SEC = 15 * 60   # รอบ resync พื้นหลัง (เผื่อพลาด trigger ตอนแก้ข้อมูล)


def _fmt_dt(dt: datetime | None, default: str) -> str:
    if not dt:
        return default
    return dt.strftime("%Y/%m/%d %H:%M:%S")


def eligible_plates(db) -> dict[str, str]:
    """ทะเบียนที่ "ควรอยู่ใน whitelist ของกล้อง" — VIP ทุกคน + Member ที่ไม่ค้างชำระและ
    ยังไม่หมดอายุ (ไม่รวม Visitor — เปลี่ยนบ่อยเกินจะ sync คุ้ม ยังเปิดผ่าน flow เดิม)
    คืน {license_plate: owner_name}
    """
    from sqlalchemy.orm import selectinload

    from app.models import PlateList
    from app.services.membership import get_payment_status, latest_paid_periods

    now = datetime.now()
    rows = (
        db.query(PlateList)
        .options(selectinload(PlateList.member))
        .filter(PlateList.list_type == "allow")
        .filter(PlateList.member_type.in_(["vip", "member"]))
        .filter((PlateList.valid_to.is_(None)) | (PlateList.valid_to >= now))
        .all()
    )
    member_ids = [r.member_id for r in rows if r.member_type == "member" and r.member_id]
    paid_map = latest_paid_periods(db, member_ids)

    result: dict[str, str] = {}
    skipped_overdue = 0
    for r in rows:
        if r.member_type == "vip":
            result[r.license_plate] = r.owner_name or ""
            continue
        if not r.member_id or not r.member:
            continue
        ps = get_payment_status(db, r.member, paid_through=paid_map.get(r.member_id))
        if ps["effective_level"] == "member":   # ไม่ถูก downgrade เพราะค้างจ่าย
            result[r.license_plate] = r.owner_name or ""
        else:
            skipped_overdue += 1

    vip_count = sum(1 for r in rows if r.member_type == "vip")
    logger.info("[excelsoo-whitelist] eligible: %d ทะเบียน (VIP=%d, Member ผ่าน=%d, "
                "Member ค้างชำระ=%d ถูกตัดออก)",
                len(result), vip_count, len(result) - vip_count, skipped_overdue)
    return result


def _diff_ops(current: dict[str, str], desired: dict[str, str]) -> list[dict]:
    """เทียบ "ที่เราคิดว่ามีอยู่แล้ว" กับ "ที่ควรมี" -> รายการคำสั่ง add/delete ที่ต้องส่ง
    (ไม่แตะทะเบียนที่ตรงกันอยู่แล้ว กันคิวยาวเกินจำเป็น)
    """
    ops: list[dict] = []
    for plate, owner in desired.items():
        if plate not in current:
            ops.append({"Action": "add", "PlateNumber": plate, "Type": _PLATE_TYPE,
                        "Start": _START_DEFAULT, "End": _END_DEFAULT})
    for plate in current:
        if plate not in desired:
            ops.append({"Action": "delete", "PlateNumber": plate, "Type": _PLATE_TYPE})
    return ops


def queue_sync_for_camera(ip: str, desired: dict[str, str]) -> int:
    """คำนวณ diff ของกล้องตัวนี้แล้วต่อคิวคำสั่งไว้ (push/heartbeat รอบถัดไปจะหยิบไปส่ง)
    คืนจำนวนคำสั่งที่ถูกคิว (0 = ไม่มีอะไรเปลี่ยน)
    """
    if not ip:
        return 0
    with _lock:
        current = _last_synced.get(ip, {})
        ops = _diff_ops(current, desired)
        if not ops:
            return 0
        # merge เข้าคิวเดิม (เผื่อยังไม่ทันถูกหยิบไปจากรอบก่อน) — เก็บคำสั่งล่าสุดต่อทะเบียน
        existing = {o["PlateNumber"]: o for o in _pending.get(ip, [])}
        for op in ops:
            existing[op["PlateNumber"]] = op
        _pending[ip] = list(existing.values())
        # อัปเดต "สิ่งที่ตั้งใจจะให้มี" ไว้ทันที (optimistic — ไม่รอ verify เพราะไม่มี CGI ให้เช็ค)
        _last_synced[ip] = dict(desired)
    return len(ops)


def pop_pending_whitelist(ip: str | None) -> list[dict] | None:
    """หยิบ (และเคลียร์) คำสั่ง whitelist ที่ค้างของ IP นี้ — เรียกจาก push handler
    ตอนตอบ response ของ heartbeat/ioinput (ตาม manual 6.6 แนะนำ ไม่ฝากกับผลอ่านป้าย)
    """
    if not ip:
        return None
    with _lock:
        ops = _pending.pop(ip, None)
    return ops or None


def sync_all_cameras(db) -> list[dict]:
    """เรียกจาก background loop เป็นระยะ (หรือปุ่ม sync ด่วนของ admin) — คำนวณทะเบียนที่
    eligible แล้วคิวคำสั่งไว้ให้กล้องทุกตัวที่ enabled คืนผลสรุปต่อกล้องไว้ log/แสดงผล

    หมายเหตุ: การ "คิว" ที่นี่ไม่ได้แปลว่าคำสั่งถึงกล้องแล้ว — จะถูกส่งจริงตอนกล้อง push
    heartbeat ครั้งถัดไป (อาจดีเลย์ได้ถึง 1 heartbeat interval ของกล้องนั้น)
    """
    from app.models import CameraConfig

    desired = eligible_plates(db)
    cameras = db.query(CameraConfig).filter(CameraConfig.enabled == True).all()  # noqa: E712
    results = []
    for cam in cameras:
        n = queue_sync_for_camera(cam.ip, desired)
        results.append({"camera_key": cam.key, "ip": cam.ip, "queued_ops": n})
        logger.info("[excelsoo-whitelist-sync] %s (%s): คิวคำสั่ง %d รายการ "
                    "(ทะเบียนที่ควรมี %d รายการ — จะส่งจริงตอน heartbeat รอบถัดไป)",
                    cam.key, cam.ip, n, len(desired))
    return results


def trigger_sync_async() -> None:
    """เตะให้ระบบ sync กล้องรอบใหม่ทันทีในเธรดแยก — ไม่บล็อก request ที่เรียก
    ใช้เรียกหลังจากมีการเปลี่ยนแปลงข้อมูลสมาชิก (เพิ่ม/แก้/ลบ/บันทึกชำระ) เพื่อให้
    ทะเบียนใหม่ถูกคิวไว้ทันที ไม่ต้องรอรอบ ~15 นาที (จะไปถึงกล้องจริงตอน heartbeat ถัดไป)
    """
    from app.database import SessionLocal

    def _run():
        try:
            with SessionLocal() as db:
                sync_all_cameras(db)
        except Exception as e:  # noqa: BLE001
            logger.error("[excelsoo-whitelist] auto-sync failed: %s", e)

    threading.Thread(target=_run, daemon=True, name="excelsoo-whitelist-auto-sync").start()
