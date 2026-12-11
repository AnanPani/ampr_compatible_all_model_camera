"""
Dahua Local Trust List Sync — เปิดไม้กั้นแบบ "0 round-trip"
=============================================================
ที่ผ่านมาไม้กั้นเปิดผ่าน flow: กล้อง push ป้ายมาหา server -> server เช็ค allow-list ในฐานข้อมูล
-> server ยิง CGI กลับไปสั่งเปิด — เป็น 2 round-trip ข้ามเน็ตเวิร์กเสมอ ไม่ว่าจะ optimize
โค้ดแค่ไหนก็ตัดตรงนี้ไม่ได้ นี่คือสาเหตุที่ยังช้ากว่าโซลูชัน "ของแท้" จากแบรนด์

Dahua ITC มี allow-list ของตัวเองเก็บในตัวกล้อง เรียกว่า "TrafficRedList" (ดู Dahua HTTP API
V3.98 บทที่ 10.3: recordUpdater.cgi กับ recordFinder.cgi) — ถ้าเอาทะเบียนไปฝากไว้ในนี้พร้อม
สิทธิ์ AuthorityList.OpenGate=true กล้องจะจำได้และ "เปิดไม้กั้นด้วยตัวเองทันที" ที่เห็นป้าย
ไม่ต้องรอถาม server เลย (ตรงกับ TrafficStrobe.ControlType ที่มี "TrafficTrustList" อยู่แล้ว
ในกล้อง — ที่ผ่านมาแค่ไม่เคยเอาทะเบียนไปใส่ในลิสต์นี้)

โมดูลนี้ทำหน้าที่ sync (reconcile) ทะเบียนที่ "ควรเปิดได้ทันที" ลงกล้องทุกตัวเป็นระยะ:
  - VIP ทุกคน + Member ที่ไม่ค้างชำระรายเดือน (ใช้เกณฑ์เดียวกับที่คิดราคา/ข้าม popup —
    ดู app/services/membership.py::get_payment_status)
  - ไม่รวม Visitor (เปลี่ยนบ่อยเกินจะ sync คุ้ม — ยังเปิดผ่าน flow เดิม server-decide ตามปกติ)

รอบ sync เป็นแบบ "resync ทั้งชุด" ทุก ~15 นาที (ดู main.py lifespan) ไม่ real-time ตอนแก้/
ระงับสิทธิ์สมาชิก — ระหว่างรอรอบถัดไป ทะเบียนที่เพิ่งถูกระงับยังเปิดได้จากในกล้องอยู่ (trade-off
ที่ยอมรับได้ตามที่ตกลงกันไว้) ส่วนรถที่ไม่ได้ลงทะเบียน/ยังไม่ sync ยังคงเปิดผ่าน flow เดิมทุกอย่าง
ไม่กระทบของเดิม (ระบบนี้เป็นแค่ "ทางลัด" เสริมให้กล้องเปิดเองได้เร็วขึ้นสำหรับรถกลุ่มที่ sync ไว้)
"""
from __future__ import annotations

import logging
import re
import threading

import requests
from requests.auth import HTTPDigestAuth
from sqlalchemy.orm import Session, selectinload

logger = logging.getLogger(__name__)

TABLE_NAME = "TrafficRedList"
_TIMEOUT = 8

# ---- แคช "ทะเบียนที่รู้ว่าอยู่ใน trust list ของกล้องแล้ว" (per camera key) ----
# ใช้กันปัญหา "relay ทำงานซ้ำ 2 ครั้ง": กล้องเปิดไม้กั้นเองจาก trust list ครั้งหนึ่ง แล้ว
# push ป้ายมาให้ server → เดิม server ยิง CGI เปิดซ้ำอีก 5-7 วิถัดมา → ไม้กั้นเปิดตอนรถ
# ผ่านไปแล้ว = ค้าง เช็คแคชนี้ก่อนตัดสินใจว่าจะยิง CGI เปิดหรือไม่ (ถ้ากล้องเปิดไปแล้ว
# ไม่ต้องยิงซ้ำ แค่บันทึก event ลง DB เฉยๆ) sync_all_cameras() อัปเดตแคชทุกรอบ
_synced_lock = threading.Lock()
_synced_plates: dict[str, set[str]] = {}   # camera_key -> {plate_number, ...}


def is_plate_in_camera_trust_list(camera_key: str, plate: str) -> bool:
    """เช็คว่าทะเบียนนี้อยู่ใน TrafficRedList ของกล้องตัวนี้แล้วหรือไม่ (จากแคชใน memory
    ที่ sync_all_cameras() อัปเดตทุกรอบ 15 นาที)
    """
    if not plate or not camera_key:
        return False
    with _synced_lock:
        cam_plates = _synced_plates.get(camera_key)
    return bool(cam_plates and plate in cam_plates)


def _remember_synced(camera_key: str, plates: set[str]) -> None:
    with _synced_lock:
        _synced_plates[camera_key] = plates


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


def _find_records(cfg: dict) -> tuple[dict[str, dict], bool]:
    """ดึง TrafficRedList ปัจจุบันในกล้องตัวนี้ -> ({plate_number: {"RecNo":..}}, reachable)
    (Dahua HTTP API 10.3.4 Find Traffic BlockList/AllowList Record)

    reachable=False เฉพาะตอน "ต่อกล้องไม่ได้เลย" (timeout/connection refused) — ใช้บอก
    sync_camera() ว่าควรข้ามกล้องนี้ไปทั้งชุดเลย ไม่ต้องเสียเวลาลอง insert ทีละทะเบียน
    (ถ้าต่อไม่ได้ตั้งแต่ find ก็จะต่อไม่ได้ตอน insert เหมือนกันทุกครั้ง — รอ timeout ซ้ำๆ
    หลายสิบรอบไม่มีประโยชน์ แค่ทำให้รอบ sync ช้าลงเฉยๆ) ถ้า error อื่น (เช่น CGI ตอบ error
    แต่เชื่อมได้) ยังถือว่า reachable=True เผื่อ insert ทำงานได้ตามปกติ
    """
    try:
        r = requests.get(
            f"{_base_url(cfg)}/cgi-bin/recordFinder.cgi",
            params={"action": "find", "name": TABLE_NAME, "count": 2000},
            auth=_auth(cfg), timeout=_TIMEOUT,
        )
        r.raise_for_status()
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
        logger.warning("[trust-list] %s unreachable — ข้ามกล้องนี้ทั้งชุด: %s", cfg.get("ip"), e)
        return {}, False
    except Exception as e:  # noqa: BLE001
        logger.warning("[trust-list] %s find failed: %s", cfg.get("ip"), e)
        return {}, True

    records: dict[int, dict] = {}
    for line in r.text.splitlines():
        line = line.strip()
        m = re.match(r"records\[(\d+)\]\.(\w+)=(.*)", line)
        if not m:
            continue
        idx, field, value = int(m.group(1)), m.group(2), m.group(3)
        records.setdefault(idx, {})[field] = value

    by_plate: dict[str, dict] = {}
    for rec in records.values():
        plate = rec.get("PlateNumber")
        if plate:
            by_plate[plate] = rec
    return by_plate, True


def _insert_record(cfg: dict, plate: str, owner: str | None) -> bool:
    """10.3.1 Insert — เพิ่มทะเบียนเข้า TrafficRedList พร้อมสิทธิ์เปิดไม้กั้น"""
    params = {
        "action": "insert", "name": TABLE_NAME,
        "PlateNumber": plate,
        "AuthorityList.OpenGate": "true",
    }
    if owner:
        params["MasterOfCar"] = owner[:15]
    try:
        r = requests.get(f"{_base_url(cfg)}/cgi-bin/recordUpdater.cgi",
                         params=params, auth=_auth(cfg), timeout=_TIMEOUT)
        if r.status_code < 400:
            return True
        logger.warning("[trust-list] %s insert %s failed: HTTP %s %s",
                       cfg.get("ip"), plate, r.status_code, r.text[:80])
        return False
    except Exception as e:  # noqa: BLE001
        logger.warning("[trust-list] %s insert %s failed: %s", cfg.get("ip"), plate, e)
        return False


def _remove_record(cfg: dict, recno: str) -> bool:
    """10.3.3 Remove — ถอดทะเบียนออกจาก TrafficRedList (หมดสิทธิ์/ระงับ/ลบสมาชิกแล้ว)"""
    try:
        r = requests.get(f"{_base_url(cfg)}/cgi-bin/recordUpdater.cgi",
                          params={"action": "remove", "name": TABLE_NAME, "recno": recno},
                          auth=_auth(cfg), timeout=_TIMEOUT)
        return r.status_code < 400
    except Exception as e:  # noqa: BLE001
        logger.warning("[trust-list] %s remove recno=%s failed: %s", cfg.get("ip"), recno, e)
        return False


def sync_camera(cfg: dict, desired: dict[str, str]) -> dict:
    """Reconcile กล้องตัวเดียว — desired = {license_plate: owner_name_or_empty}
    เพิ่มตัวที่ขาด, ถอดตัวที่ไม่ควรอยู่แล้วออก, ไม่แตะตัวที่ตรงกันอยู่แล้ว (ลดจำนวน CGI call)
    """
    current, reachable = _find_records(cfg)
    if not reachable:
        # ต่อกล้องไม่ได้ตั้งแต่ต้น — ข้ามทั้งชุด ไม่ลอง insert ทีละทะเบียน (จะ timeout ซ้ำๆ
        # ไม่มีประโยชน์ แค่ทำให้รอบ sync ช้าลงเฉยๆ) รอบถัดไปจะลองใหม่เองอัตโนมัติ
        return {"ip": cfg.get("ip"), "inserted": 0, "removed": 0, "unchanged": 0,
                "errors": 0, "skipped": True}

    inserted = removed = unchanged = errors = 0

    for plate, owner in desired.items():
        if plate in current:
            unchanged += 1
            continue
        if _insert_record(cfg, plate, owner):
            inserted += 1
        else:
            errors += 1

    for plate, rec in current.items():
        if plate not in desired:
            recno = rec.get("RecNo")
            if not recno:
                continue
            if _remove_record(cfg, recno):
                removed += 1
            else:
                errors += 1

    # ---- Self-verify: query TrafficRedList กลับมาดูว่าที่ยิงไปเข้าจริงไหม ----
    # เคยเจอเคส "CGI ตอบ OK แต่กล้องไม่เก็บ" ตอนใช้พารามิเตอร์ผิดรูปแบบ (ดูเคส
    # openStrobe เดิมที่ยิง info[0].xxx แทน info.xxx แล้วเงียบ) จะจับได้ทันทีตรงนี้
    verify_result, verify_ok = _find_records(cfg)
    missing = [p for p in desired if p not in verify_result]
    if missing:
        logger.error(
            "[trust-list] %s VERIFY FAILED — insert ตอบ OK แต่กล้องไม่เก็บ %d ทะเบียน "
            "(ตัวอย่าง: %s) → มักเป็นพารามิเตอร์ CGI ผิดรูปแบบ หรือ AuthorityList "
            "ไม่ได้รับการยอมรับในเฟิร์มแวร์รุ่นนี้",
            cfg.get("ip"), len(missing), missing[:5],
        )

    return {"ip": cfg.get("ip"), "inserted": inserted, "removed": removed,
            "unchanged": unchanged, "errors": errors,
            "verify_missing": len(missing),
            "verify_actual_count": len(verify_result)}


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
        cfg = {"ip": cam.ip, "port": cam.port, "username": cam.username, "password": cam.password}
        res = sync_camera(cfg, desired)
        res["camera_key"] = cam.key
        results.append(res)
        # จำ "ทะเบียนที่อยู่ในกล้องตัวนี้แล้ว" ไว้ในแคช — ให้ dispatch_event เช็คก่อนยิง CGI
        # เปิดไม้กั้น (กันเปิดซ้ำที่กล้องเปิดเองไปแล้ว) — เฉพาะกล้องที่ต่อได้เท่านั้น กล้อง
        # ที่ skipped/error ปล่อยแคชเดิม (ยังคงถือว่ามี list ที่เคย sync ไว้ไม่หาย)
        # แคช trust list ในกล้อง — ใช้ "ที่ verify แล้วว่ามีจริง" ไม่ใช่ "ที่ตั้งใจส่งไป"
        # (กัน case กล้องตอบ OK แต่ไม่เก็บ → server จะได้ไม่ suppress relay ผิด แล้วรถผ่านไม่ได้)
        if not res.get("skipped"):
            actual = set(desired.keys()) - set()   # placeholder for readability
            # ถ้ามี verify_missing = มีบางตัวที่ไม่เก็บจริง เอาแค่ที่กล้องยืนยันว่ามี
            if res.get("verify_missing", 0) > 0:
                # re-fetch ล่าสุด (ที่เพิ่งดึงใน sync_camera) ผ่าน _find_records ตรงๆ
                verified_current, _ = _find_records(
                    {"ip": cam.ip, "port": cam.port, "username": cam.username,
                     "password": cam.password}
                )
                actual = set(verified_current.keys()) & set(desired.keys())
            _remember_synced(cam.key, actual)
        verify_note = ""
        if res.get("verify_missing"):
            verify_note = (f" ⚠️ VERIFY FAILED: กล้องเก็บจริง {res.get('verify_actual_count')} "
                            f"จาก {len(desired)} ({res['verify_missing']} ตัวไม่เก็บ)")
        logger.info("[trust-list-sync] %s (%s): +%d -%d =%d errors=%d "
                    "(ทะเบียนที่ควรมี %d รายการ)%s",
                    cam.key, cam.ip, res["inserted"], res["removed"], res["unchanged"],
                    res["errors"], len(desired), verify_note)
    return results
