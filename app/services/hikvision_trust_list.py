"""
Hikvision Local Trust List Sync — เปิดไม้กั้นแบบ "0 round-trip"
=================================================================
ที่ผ่านมาไม้กั้นเปิดผ่าน flow: กล้อง push ป้ายมาหา server -> server เช็ค allow-list ในฐานข้อมูล
-> server ยิง ISAPI กลับไปสั่งเปิด — เป็น 2 round-trip ข้ามเน็ตเวิร์กเสมอ ไม่ว่าจะ optimize
โค้ดแค่ไหนก็ตัดตรงนี้ไม่ได้ นี่คือสาเหตุที่ยังช้ากว่าโซลูชัน "ของแท้" จากแบรนด์

Hikvision ANPR (DS-TMC200-E1) มี whitelist ในตัวกล้องเรียกว่า "VCL" (Vehicle Control List) —
ตั้ง Control Mode = "By Camera" ที่หน้าเว็บกล้อง + ตั้ง Whitelist Vehicle = "Open Gate"
กล้องจะเปิดไม้กั้นด้วยตัวเองทันทีที่เห็นป้ายที่อยู่ใน whitelist โดยไม่ต้องรอถาม server เลย
(อ้างอิง: "Fast guide for ANPR of TCG camera via ISAPI" — 2) configure white/black list,
section "Control barrier by the license plate stored in the camera")

โมดูลนี้ทำหน้าที่ sync (reconcile) ทะเบียนที่ "ควรเปิดได้ทันที" ลงกล้องทุกตัวเป็นระยะ:
  - VIP ทุกคน + Member ที่ไม่ค้างชำระรายเดือน (ใช้เกณฑ์เดียวกับที่คิดราคา/ข้าม popup —
    ดู app/services/membership.py::get_payment_status)
  - ไม่รวม Visitor (เปลี่ยนบ่อยเกินจะ sync คุ้ม — ยังเปิดผ่าน flow เดิม server-decide ตามปกติ)

รอบ sync เป็นแบบ "resync ทั้งชุด" ทุก ~15 นาที (ดู main.py lifespan) ไม่ real-time ตอนแก้/
ระงับสิทธิ์สมาชิก — ระหว่างรอรอบถัดไป ทะเบียนที่เพิ่งถูกระงับยังเปิดได้จากในกล้องอยู่ (trade-off
ที่ยอมรับได้ตามที่ตกลงกันไว้) ส่วนรถที่ไม่ได้ลงทะเบียน/ยังไม่ sync ยังคงเปิดผ่าน flow เดิมทุกอย่าง
ไม่กระทบของเดิม (ระบบนี้เป็นแค่ "ทางลัด" เสริมให้กล้องเปิดเองได้เร็วขึ้นสำหรับรถกลุ่มที่ sync ไว้)

การทำงานเทียบกับตอนใช้กล้อง Dahua ITC เดิม (ดู git history — services/dahua_trust_list.py):
  - Dahua: ยิง /cgi-bin/recordUpdater.cgi กับ recordFinder.cgi (custom Dahua HTTP API)
  - Hikvision: ยิง /ISAPI/ITC/Entrance/VCL (มาตรฐาน ISAPI) — PUT เพิ่มทีละใบ, DELETE ถอด
  - Hikvision ไม่มี "find all" endpoint ทางการที่ readable แบบ Dahua's recordFinder — ใช้
    "list of desired plates ครั้งล่าสุด" ใน memory เทียบว่าอะไรควรอยู่/ถอด แล้ว retry
    insert/delete ทุกทะเบียนทุกรอบ (idempotent — ถ้ามีอยู่แล้ว insert ซ้ำ = no-op)
"""
from __future__ import annotations

import logging
import threading

import requests
from requests.auth import HTTPDigestAuth
from sqlalchemy.orm import Session, selectinload

logger = logging.getLogger(__name__)

_TIMEOUT = 8

# listType ของ VCL — จากสเปก "Fast guide" section 2) configure white/black list:
#   0=Whitelist, 1=Blacklist, 2=Graylist, 3=Yellolist, 4=Otherlist
LIST_TYPE_WHITELIST = 0

# ---- แคช "ทะเบียนที่รู้ว่าอยู่ใน VCL ของกล้องแล้ว" (per camera key) ----
# ใช้กันปัญหา "relay ทำงานซ้ำ 2 ครั้ง": กล้องเปิดไม้กั้นเองจาก VCL ครั้งหนึ่ง แล้ว push ป้าย
# มาให้ server → เดิม server ยิง ISAPI เปิดซ้ำอีก 5-7 วิถัดมา → ไม้กั้นเปิดตอนรถผ่านไปแล้ว
# = ค้าง เช็คแคชนี้ก่อนตัดสินใจว่าจะยิง ISAPI เปิดหรือไม่ (ถ้ากล้องเปิดไปแล้ว ไม่ต้องยิงซ้ำ แค่
# บันทึก event ลง DB เฉยๆ) sync_all_cameras() อัปเดตแคชทุกรอบ
_synced_lock = threading.Lock()
_synced_plates: dict[str, set[str]] = {}   # camera_key -> {plate_number, ...}

# ---- แคช "รอบล่าสุดที่ sync สำเร็จ" per camera — ใช้เทียบกับรอบใหม่ว่าต้องถอนอะไรออก ----
# (Hikvision ISAPI ไม่มี endpoint dump ทั้ง whitelist มาตรฐาน ต้องจำเองว่าเคย push อะไรไป)
_last_pushed_lock = threading.Lock()
_last_pushed: dict[str, set[str]] = {}     # camera_key -> {plate_number, ...}


def is_plate_in_camera_trust_list(camera_key: str, plate: str) -> bool:
    """เช็คว่าทะเบียนนี้อยู่ใน VCL ของกล้องตัวนี้แล้วหรือไม่ (จากแคชใน memory ที่
    sync_all_cameras() อัปเดตทุกรอบ 15 นาที)
    """
    if not plate or not camera_key:
        return False
    with _synced_lock:
        cam_plates = _synced_plates.get(camera_key)
    return bool(cam_plates and plate in cam_plates)


def _remember_synced(camera_key: str, plates: set[str]) -> None:
    with _synced_lock:
        _synced_plates[camera_key] = plates


def _remember_pushed(camera_key: str, plates: set[str]) -> None:
    with _last_pushed_lock:
        _last_pushed[camera_key] = plates


def _get_last_pushed(camera_key: str) -> set[str]:
    with _last_pushed_lock:
        return set(_last_pushed.get(camera_key) or set())


def trigger_sync_async() -> None:
    """เตะให้ระบบ sync กล้องรอบใหม่ทันทีในเธรดแยก — ไม่บล็อก request ที่เรียก
    ใช้เรียกหลังจากมีการเปลี่ยนแปลงข้อมูลสมาชิก (เพิ่ม/แก้/ลบ/บันทึกชำระ) เพื่อให้
    ทะเบียนใหม่มีผลในกล้องทันที ไม่ต้องรอรอบ 15 นาที และไม่ต้องกดปุ่ม Sync เอง
    ทำให้ประสบการณ์ใช้งานเหมือน "แก้แล้วใช้ได้เลย"
    """
    from app.database import SessionLocal

    def _run():
        try:
            with SessionLocal() as db:
                sync_all_cameras(db)
        except Exception as e:  # noqa: BLE001
            logger.error("[trust-list] auto-sync failed: %s", e)

    # daemon=True: ไม่ถือเธรดค้างตอน server shutdown
    threading.Thread(target=_run, daemon=True, name="trust-list-auto-sync").start()


def _base_url(cfg: dict) -> str:
    return f"http://{cfg['ip']}:{cfg['port']}"


def _auth(cfg: dict) -> HTTPDigestAuth:
    return HTTPDigestAuth(cfg["username"], cfg["password"])


def _insert_record(cfg: dict, plate: str, owner: str | None) -> bool:
    """PUT /ISAPI/ITC/Entrance/VCL — เพิ่มทะเบียน 1 ใบเข้า whitelist
    idempotent: ถ้าทะเบียนนี้มีอยู่แล้วในกล้อง จะ update record เดิม (ตามสเปก
    "Add or modify one license plate to list" — ดูใน Fast guide หน้า 6)
    """
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<SetVCLData>'
        '<VCLDataList>'
        '<singleVCLData>'
        '<id>0</id>'
        '<runNum>0</runNum>'
        f'<listType>{LIST_TYPE_WHITELIST}</listType>'
        f'<plateNum>{plate}</plateNum>'
        '<cardNo/>'
        '<startTime>0000-00-00T00:00:00Z</startTime>'
        '<endTime>0000-00-00T00:00:00Z</endTime>'
        '</singleVCLData>'
        '</VCLDataList>'
        '</SetVCLData>'
    )
    # owner ยังไม่มี field ใน singleVCLData ตามสเปกนี้ (Fast guide) — ทิ้งไว้เผื่อ
    # เฟิร์มแวร์ใหม่ที่รองรับใน field เสริม (ยังไม่ใส่เพื่อไม่ให้ payload พังกับรุ่นเก่า)
    _ = owner
    try:
        r = requests.put(
            f"{_base_url(cfg)}/ISAPI/ITC/Entrance/VCL",
            data=xml, auth=_auth(cfg),
            headers={"Content-Type": "application/xml"},
            timeout=_TIMEOUT,
        )
        if r.status_code < 400:
            return True
        logger.warning("[trust-list] %s insert %s failed: HTTP %s %s",
                       cfg.get("ip"), plate, r.status_code, r.text[:120])
        return False
    except Exception as e:  # noqa: BLE001
        logger.warning("[trust-list] %s insert %s failed: %s", cfg.get("ip"), plate, e)
        return False


def _remove_record(cfg: dict, plate: str) -> bool:
    """DELETE /ISAPI/ITC/Entrance/VCL — ถอดทะเบียน 1 ใบออกจาก whitelist
    (Fast guide: "Delete one license plate to list") — เงื่อนไข delVCLCond=1 + plateNum
    """
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<VCLDelCond>'
        '<delVCLCond>1</delVCLCond>'
        f'<plateNum>{plate}</plateNum>'
        '<plateColor>0</plateColor>'
        '<plateType>0</plateType>'
        '<cardNo/>'
        '</VCLDelCond>'
    )
    try:
        r = requests.delete(
            f"{_base_url(cfg)}/ISAPI/ITC/Entrance/VCL",
            data=xml, auth=_auth(cfg),
            headers={"Content-Type": "application/xml"},
            timeout=_TIMEOUT,
        )
        return r.status_code < 400
    except Exception as e:  # noqa: BLE001
        logger.warning("[trust-list] %s remove %s failed: %s", cfg.get("ip"), plate, e)
        return False


def _reachable(cfg: dict) -> bool:
    """เช็คแบบเบา ๆ ก่อน sync ว่ากล้องต่อได้ไหม — ถ้าต่อไม่ได้ตั้งแต่ต้นข้ามทั้งรอบ ไม่ต้อง
    ลอง insert ทีละทะเบียน (จะ timeout ซ้ำๆ ไม่มีประโยชน์ แค่ทำให้รอบ sync ช้าลงเฉยๆ)
    ใช้ deviceInfo (ISAPI มาตรฐาน ทุกรุ่น) — เบากว่าลอง insert
    """
    try:
        r = requests.get(
            f"{_base_url(cfg)}/ISAPI/System/deviceInfo",
            auth=_auth(cfg), timeout=min(_TIMEOUT, 4),
        )
        return r.status_code < 400
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
        return False
    except Exception:  # noqa: BLE001
        return True   # error อื่นถือว่าเชื่อมได้ เผื่อ VCL insert ทำงานได้อยู่


def sync_camera(cfg: dict, desired: dict[str, str]) -> dict:
    """Reconcile กล้องตัวเดียว — desired = {license_plate: owner_name_or_empty}
    เทียบกับ "ที่เคย push ไปรอบล่าสุด" ในแคช: ถอนตัวที่หายไป, ใส่ตัวใหม่, ตัวที่ยังอยู่เหมือน
    เดิมข้ามได้ (Hikvision insert เป็น idempotent แต่เราลดจำนวน HTTP call เพื่อความเร็ว)
    """
    if not _reachable(cfg):
        logger.warning("[trust-list] %s unreachable — ข้ามกล้องนี้ทั้งรอบ", cfg.get("ip"))
        return {"ip": cfg.get("ip"), "inserted": 0, "removed": 0, "unchanged": 0,
                "errors": 0, "skipped": True}

    cam_key_for_cache = cfg.get("key") or cfg.get("ip") or ""
    previously_pushed = _get_last_pushed(cam_key_for_cache)
    desired_set = set(desired.keys())

    to_insert = desired_set - previously_pushed
    to_remove = previously_pushed - desired_set
    unchanged = desired_set & previously_pushed

    inserted = removed = errors = 0
    successfully_present: set[str] = set(unchanged)   # ที่ยังอยู่จากรอบเก่า

    for plate in to_insert:
        if _insert_record(cfg, plate, desired.get(plate) or None):
            inserted += 1
            successfully_present.add(plate)
        else:
            errors += 1

    for plate in to_remove:
        if _remove_record(cfg, plate):
            removed += 1
        else:
            errors += 1
            # ถอนไม่สำเร็จ = ยังอยู่ในกล้อง ต้องนับว่ายังอยู่ ไม่งั้นรอบหน้าจะไม่พยายามถอนซ้ำ
            successfully_present.add(plate)

    _remember_pushed(cam_key_for_cache, successfully_present)

    return {
        "ip": cfg.get("ip"),
        "inserted": inserted,
        "removed": removed,
        "unchanged": len(unchanged),
        "errors": errors,
    }


def eligible_plates(db: Session) -> dict[str, str]:
    """ทะเบียนที่ "ควรเปิดไม้กั้นได้ทันทีจากในตัวกล้องเอง" — VIP ทุกคน + Member ที่ไม่ค้างชำระ
    และยังไม่หมดอายุ — ไม่รวม Visitor (เปลี่ยนบ่อยเกินจะ sync คุ้ม)
    คืน {license_plate: owner_name}

    เกณฑ์ตัดออก:
      - list_type != "allow" (block/สถานะระงับ)
      - หมดอายุแล้ว (valid_to < now)
      - ไม่ใช่ VIP และไม่ใช่ Member (เช่น Visitor)
      - Member ที่ค้างชำระรายเดือน
    """
    from datetime import datetime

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
    # batch query กัน N+1 (เหมือนที่แก้หน้าค้างชำระ) — ดึงงวดล่าสุดของทุกสมาชิกทีเดียว
    member_ids = [r.member_id for r in rows if r.member_type == "member" and r.member_id]
    paid_map = latest_paid_periods(db, member_ids)

    result: dict[str, str] = {}
    skipped_overdue = 0
    for r in rows:
        if r.member_type == "vip":
            result[r.license_plate] = r.owner_name or ""
            continue
        # member — ต้องไม่ค้างชำระ (เกณฑ์เดียวกับที่คิดราคา/ข้าม popup ให้)
        if not r.member_id or not r.member:
            continue
        ps = get_payment_status(db, r.member, paid_through=paid_map.get(r.member_id))
        if ps["effective_level"] == "member":   # ไม่ถูก downgrade เป็น visitor เพราะค้างจ่าย
            result[r.license_plate] = r.owner_name or ""
        else:
            skipped_overdue += 1

    vip_count = sum(1 for r in rows if r.member_type == "vip")
    logger.info("[trust-list] eligible: %d ทะเบียน (VIP=%d, Member ผ่าน=%d, "
                "Member ค้างชำระ=%d ถูกตัดออก)",
                len(result), vip_count, len(result) - vip_count, skipped_overdue)
    return result


def sync_all_cameras(db: Session) -> list[dict]:
    """เรียกจาก background job เป็นระยะ (หรือปุ่ม sync ด่วนของ admin) — sync ทะเบียนที่ eligible
    ลงกล้องทุกตัวที่ enabled อยู่ คืนผลลัพธ์ต่อกล้องไว้ log/แสดงผล
    """
    from app.models import CameraConfig

    desired = eligible_plates(db)
    cameras = db.query(CameraConfig).filter(CameraConfig.enabled == True).all()  # noqa: E712
    results = []
    for cam in cameras:
        cfg = {
            "ip": cam.ip, "port": cam.port,
            "username": cam.username, "password": cam.password,
            "key": cam.key,
        }
        res = sync_camera(cfg, desired)
        res["camera_key"] = cam.key
        results.append(res)
        # จำ "ทะเบียนที่อยู่ในกล้องตัวนี้แล้ว" ไว้ในแคช — ให้ dispatch_event เช็คก่อนยิง ISAPI
        # เปิดไม้กั้น (กันเปิดซ้ำที่กล้องเปิดเองไปแล้ว) — เฉพาะกล้องที่ต่อได้เท่านั้น กล้อง
        # ที่ skipped/error ปล่อยแคชเดิมไว้ (ยังคงถือว่ามี list ที่เคย sync ไว้ไม่หาย)
        if not res.get("skipped"):
            _remember_synced(cam.key, _get_last_pushed(cam.key))
        logger.info("[trust-list-sync] %s (%s): +%d -%d =%d errors=%d "
                    "(ทะเบียนที่ควรมี %d รายการ)",
                    cam.key, cam.ip, res["inserted"], res["removed"], res["unchanged"],
                    res["errors"], len(desired))
    return results
