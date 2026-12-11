"""
Cashier API — คิดค่าจอด, เก็บเงิน (ออกสลิป), รายงานรายได้
========================================================
- GET  /api/cashier/quote?plate=  หรือ ?event_id=   (ทุก role)  → คำนวณค่าจอด
- POST /api/cashier/collect                          (ทุก role)  → บันทึกการเก็บเงิน + slip_no
- GET  /api/cashier/transactions                     (admin)     → รายการ + สรุปรายได้
"""
from __future__ import annotations

import math
from datetime import datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import desc, func
from sqlalchemy.orm import Session

from app.config import CAMERA_DIRECTION, CAMERA_VEHICLE_TYPE  # noqa: F401
from app.database import get_db
from app.models import AnprEvent, ParkingTransaction, PlateList, ShiftSubmission, Stamp, User
from app.schemas import CollectIn, TransactionOut
from app.services.auth import get_current_user, require_admin
from app.services import camera_vendor
from app.services.pricing import load_pricing, quote as price_quote, quote_unknown

router = APIRouter(prefix="/api/cashier", tags=["cashier"])


def _member_level(db: Session, plate: str) -> tuple[str, str]:
    """คืน (member_level, list_status) ของป้าย — ไม่อยู่ในลิสต์ = visitor/unknown
    Auto downgrade: ถ้าระดับ "member" แต่ค้างชำระรายเดือน → ลดเป็น "visitor"
    (ระบบจะคิดราคา visitor ที่ตู้แทน → บีบให้สมาชิกไปจ่ายค้าง)
    """
    from app.services.membership import get_payment_status, is_enforceable_overdue

    row = db.query(PlateList).filter(PlateList.license_plate == plate).first()
    if not row:
        return "visitor", "unknown"
    status = "allowed" if row.list_type == "allow" else "blocked"
    level = row.member_type or "visitor"

    # ถ้าเป็น member และผูกกับ Member ในระบบ → เช็คค้างชำระ
    # (เฉพาะสมาชิกที่เคยมีประวัติจ่ายแล้วขาดงวด — สมาชิกที่ไม่มีประวัติจ่ายเลยไม่ถูกลดระดับ)
    if level == "member" and row.member_id:
        member = row.member
        if member:
            ps = get_payment_status(db, member)
            if is_enforceable_overdue(ps):
                return "visitor", status   # downgrade
    return level, status


def _settled_txn(db: Session, plate: str, entry_ev: AnprEvent) -> ParkingTransaction | None:
    """บิลที่ "ใช้" รอบเข้านี้ไปแล้ว (ถ้ามี) — ผูกด้วย entry_event_id หรือ (ป้าย + เวลาเข้าตรงกัน)
    อย่างหลังไว้รองรับบิลเก่าที่เก็บก่อนมีคอลัมน์ entry_event_id
    """
    return (
        db.query(ParkingTransaction)
        .filter(
            ParkingTransaction.license_plate == plate,
            (ParkingTransaction.entry_event_id == entry_ev.id)
            | (ParkingTransaction.entry_time == entry_ev.event_time),
        )
        .order_by(desc(ParkingTransaction.id))
        .first()
    )


def _find_entry(
    db: Session, plate: str, before: datetime
) -> tuple[AnprEvent | None, ParkingTransaction | None]:
    """หา event ขาเข้าล่าสุดของป้าย ก่อนเวลา before → คืน (entry, settled_txn)

    - entry ล่าสุด "ยังไม่เคยถูกเก็บเงิน"  → (entry, None)  = รอบจอดที่ยังเปิดอยู่ คิดค่าจอดได้
    - entry ล่าสุด "เก็บเงินไปแล้ว"        → (None, txn)    = ไม่มีรอบจอดเปิดอยู่ ห้ามเก็บซ้ำ
    - ไม่เคยมี entry เลย                     → (None, None)

    ตั้งใจ "ไม่ย้อนไปหา entry เก่ากว่า" เมื่อตัวล่าสุดถูกใช้แล้ว — ไม่งั้นจะไปจับคู่รอบเก่าที่จ่ายไปแล้ว
    (หรือรอบที่ไม่มีใครเก็บเงิน) ได้ระยะเวลาจอดข้ามวันผิดๆ แล้วเด้งคิดเงินซ้ำวนไปเรื่อยๆ
    """
    rows = (
        db.query(AnprEvent)
        .filter(AnprEvent.license_plate == plate, AnprEvent.event_time <= before)
        .order_by(desc(AnprEvent.event_time))
        .limit(50)
        .all()
    )
    for ev in rows:
        if CAMERA_DIRECTION.get(ev.camera_key) == "in":
            txn = _settled_txn(db, plate, ev)
            return (None, txn) if txn else (ev, None)
    return None, None


def _fmt_duration_short(minutes: int) -> str:
    """แปลงนาที -> ข้อความสั้นสำหรับป้าย LED เช่น '1 ชม. 45 นาที'"""
    minutes = max(0, int(minutes or 0))
    h, m = divmod(minutes, 60)
    if h and m:
        return f"{h} ชม. {m} นาที"
    if h:
        return f"{h} ชม."
    return f"{m} นาที"


def _find_exit_camera_cfg(db: Session, plate: str) -> dict | None:
    """หากล้องขาออกล่าสุดของป้ายนี้ — ใช้ยิงข้อความ LED "ค่าจอด" หลังคิดเงินเสร็จ
    (collect() ไม่ได้รับ camera_key มาด้วย ต้องย้อนหา event ขาออกล่าสุดเอง)
    """
    from app.config import get_camera_cfg

    rows = (
        db.query(AnprEvent)
        .filter(AnprEvent.license_plate == plate)
        .order_by(desc(AnprEvent.event_time))
        .limit(50)
        .all()
    )
    for ev in rows:
        if CAMERA_DIRECTION.get(ev.camera_key) == "out":
            return get_camera_cfg(ev.camera_key)
    return None


@router.get("/quote")
def quote(
    plate: str | None = Query(None),
    event_id: int | None = Query(None),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """คำนวณค่าจอดของป้าย (จาก event ขาออก หรือ ป้าย+เวลาปัจจุบัน)"""
    exit_ev: AnprEvent | None = None
    # event ทุกตัวประทับเวลาด้วย datetime.now() (เวลาเครื่อง server) — ต้องใช้นาฬิกาเดียวกันตอนไม่มี event_id
    # ไม่งั้น utcnow() ช้ากว่า 7 ชม. ทำให้ entry ที่เพิ่งเข้าไม่ถึง 7 ชม. "อยู่ในอนาคต" แล้วจับคู่ผิดรอบ
    exit_time = datetime.now()
    exit_snapshot = None
    exit_plate_img = None

    if event_id is not None:
        exit_ev = db.query(AnprEvent).filter(AnprEvent.id == event_id).first()
        if not exit_ev:
            raise HTTPException(404, "ไม่พบ event")
        plate = exit_ev.license_plate
        exit_time = exit_ev.event_time
        exit_snapshot = exit_ev.snapshot_path
        exit_plate_img = exit_ev.plate_image_path

    if not plate:
        raise HTTPException(400, "ต้องระบุ plate หรือ event_id")

    entry_ev, settled_txn = _find_entry(db, plate, exit_time)
    member_level, list_status = _member_level(db, plate)

    # event ขาออกนี้ถูกเก็บเงินไปแล้วหรือยัง (เปิด popup ซ้ำจาก event เดิม) — นับเป็น "เก็บแล้ว" เหมือนกัน
    if exit_ev is not None and settled_txn is None:
        settled_txn = (
            db.query(ParkingTransaction)
            .filter(ParkingTransaction.exit_event_id == exit_ev.id)
            .order_by(desc(ParkingTransaction.id))
            .first()
        )

    # สมาชิก VIP/Member (allow, ไม่ค้างจ่าย) → ไม่ต้องเก็บเงิน — ฝั่ง UI ใช้ข้าม popup คิดเงินทุกทางเข้า
    # (กล้องอ่านเอง / รปภ. กรอกมือ / แตะบัตร) ไม่ใช่แค่ทางที่กล้องส่ง event เข้ามา
    member_free = member_level in ("vip", "member") and list_status == "allowed"

    # ประเภทรถ: อิงทะเบียนที่ "ลงทะเบียนไว้" ก่อน (แม่นสุด — ไม่ขึ้นกับว่าเข้ากล้องเลนไหน)
    # เพราะไซต์ที่กล้องเข้า/ออกใช้ร่วมกันทั้งรถยนต์+มอไซค์ เดาจากเลนกล้องได้ผิด ทำให้คิดราคา
    # สมาชิกมอไซค์เป็นราคารถยนต์ — ไม่งั้น fallback ไปที่ vehicle_type ที่บันทึกไว้ตอน dispatch
    # (ก็ผ่านการอิงทะเบียนมาแล้วเหมือนกัน) แล้วค่อยเดาจากเลนกล้องเป็นตัวสุดท้าย
    plate_row = db.query(PlateList).filter(PlateList.license_plate == plate).first()
    vehicle_type = plate_row.vehicle_type if plate_row else None
    if not vehicle_type and exit_ev:
        vehicle_type = exit_ev.vehicle_type or CAMERA_VEHICLE_TYPE.get(exit_ev.camera_key)
    if not vehicle_type and entry_ev:
        vehicle_type = entry_ev.vehicle_type or CAMERA_VEHICLE_TYPE.get(entry_ev.camera_key)
    vehicle_type = vehicle_type or "car"

    matched = entry_ev is not None
    if matched:
        duration_min = max(0, math.ceil((exit_time - entry_ev.event_time).total_seconds() / 60))
    else:
        duration_min = 0

    # เตือนเวลาจอด "นานผิดปกติ" — มักเกิดจากจับคู่เวลาเข้าผิด (entry วันนี้ขาด → ไปจับของวันก่อน)
    # ข้ามวัน หรือ > 12 ชม. → ให้แคชเชียร์ตรวจเวลาเข้าก่อนเก็บเงิน
    long_stay = False
    if entry_ev and duration_min > 0:
        crossed_days = (exit_time.date() - entry_ev.event_time.date()).days
        long_stay = crossed_days >= 1 or duration_min > 720

    # ----- เช็คความมั่นใจ ANPR (เตือนเคสฝนตก/อ่านป้ายไม่ชัด) -----
    from app.routers.settings import load_low_confidence_threshold
    threshold = load_low_confidence_threshold(db)
    exit_conf = exit_ev.confidence if exit_ev else None
    entry_conf = entry_ev.confidence if entry_ev else None
    conf_vals = [c for c in (exit_conf, entry_conf) if c is not None]
    min_conf = min(conf_vals) if conf_vals else None
    confidence_info = {
        "exit": exit_conf,
        "entry": entry_conf,
        "min": min_conf,
        "threshold": threshold,
        "low": min_conf is not None and min_conf < threshold,
    }

    config = load_pricing(db)
    if settled_txn is not None:
        # รอบนี้เก็บเงินไปแล้ว — ไม่คิดซ้ำ (fee = 0) ให้ UI แสดงเตือนและปิดปุ่มเก็บเงิน
        q = {"free_minutes": 0, "hourly_rate": 0, "fee": 0,
             "breakdown": [f"รอบนี้เก็บเงินแล้ว (สลิป {settled_txn.slip_no}) — ไม่ต้องเก็บซ้ำ"]}
    elif list_status == "unknown":
        # ป้ายไม่รู้จัก/อ่านไม่ออก → ฟรี 30 นาที แล้วคิดรายชั่วโมงปัดเศษขึ้น
        q = quote_unknown(config, duration_min, vehicle_type)
    else:
        q = price_quote(config, duration_min, vehicle_type, member_level)

    # ----- เช็คสถานะ overdue (ถ้าเป็นสมาชิก) -----
    from app.services.membership import get_plate_payment_status
    monthly_fee = float(((config.get(vehicle_type) or {}).get("member") or {}).get("monthly_fee") or 0)
    payment_status = get_plate_payment_status(db, plate, monthly_fee=monthly_fee)
    overdue_info = None
    from app.services.membership import is_enforceable_overdue
    if payment_status and payment_status["is_member"] and is_enforceable_overdue(payment_status):
        # สมาชิกค้างชำระ — แจ้งให้ cashier เห็น
        overdue_info = {
            "original_level": "member",
            "paid_through": payment_status["paid_through"],
            "current_period": payment_status["current_period"],
            "months_overdue": payment_status["months_overdue"],
            "owed_amount": payment_status["owed_amount"],
            "message": f"สมาชิกค้างชำระค่าจอด {payment_status['months_overdue']} เดือน — คิดราคา Visitor",
        }

    return {
        "plate": plate,
        "vehicle_type": vehicle_type,
        "member_level": member_level,
        "list_status": list_status,
        "member_free": member_free,
        "already_settled": settled_txn is not None,
        "settled_slip_no": settled_txn.slip_no if settled_txn else None,
        "settled_at": settled_txn.created_at.isoformat() if settled_txn else None,
        "entry_event_id": entry_ev.id if entry_ev else None,
        "exit_event_id": exit_ev.id if exit_ev else None,
        "overdue": overdue_info,
        "long_stay": long_stay,
        "confidence": confidence_info,
        "matched": matched,
        "entry": {
            "time": entry_ev.event_time.isoformat(),
            "snapshot_path": entry_ev.snapshot_path,
            "plate_image_path": entry_ev.plate_image_path,
        } if entry_ev else None,
        "exit": {
            "time": exit_time.isoformat(),
            "snapshot_path": exit_snapshot,
            "plate_image_path": exit_plate_img,
        },
        "duration_min": duration_min,
        "free_minutes": q["free_minutes"],
        "hourly_rate": q["hourly_rate"],
        "fee": q["fee"],
        "breakdown": q["breakdown"],
    }


def _gen_slip_no(db: Session, now: datetime) -> str:
    start = datetime.combine(now.date(), time.min)
    seq = db.query(func.count(ParkingTransaction.id)).filter(
        ParkingTransaction.created_at >= start
    ).scalar() or 0
    return f"{now:%y%m%d}-{seq + 1:04d}"


@router.post("/collect")
def collect(
    payload: CollectIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """บันทึกการเก็บเงิน + ออกเลขสลิป (รวมส่วนลด + ตราประทับ)

    กันเก็บซ้ำ: รอบจอด (event ขาเข้า) หรือ event ขาออกเดียวกัน เก็บเงินได้ "ครั้งเดียว" —
    เก็บซ้ำจะตอบ 409 พร้อมเลขสลิปเดิม (เดิมไม่ตรวจเลย ป้ายเดิมจึงเก็บเงินวนได้ไม่จำกัด)
    """
    now = datetime.utcnow()

    entry_event_id = payload.entry_event_id
    exit_event_id = payload.exit_event_id
    # client รุ่นเก่า/หน้าเก็บเงินมือที่ไม่ส่ง id มา → หา entry ที่ยังเปิดอยู่เองจากป้าย+เวลาออก
    if entry_event_id is None and payload.entry_time is not None:
        ev = (
            db.query(AnprEvent)
            .filter(AnprEvent.license_plate == payload.license_plate,
                    AnprEvent.event_time == payload.entry_time)
            .order_by(desc(AnprEvent.id))
            .first()
        )
        if ev and CAMERA_DIRECTION.get(ev.camera_key) == "in":
            entry_event_id = ev.id

    dup_filters = []
    if entry_event_id is not None:
        dup_filters.append(ParkingTransaction.entry_event_id == entry_event_id)
    if exit_event_id is not None:
        dup_filters.append(ParkingTransaction.exit_event_id == exit_event_id)
    if payload.entry_time is not None:   # บิลเก่าที่ยังไม่มี entry_event_id
        dup_filters.append(
            (ParkingTransaction.license_plate == payload.license_plate)
            & (ParkingTransaction.entry_time == payload.entry_time)
        )
    if dup_filters:
        from sqlalchemy import or_
        dup = (
            db.query(ParkingTransaction)
            .filter(or_(*dup_filters))
            .order_by(desc(ParkingTransaction.id))
            .first()
        )
        if dup:
            raise HTTPException(
                409,
                f"ทะเบียน {payload.license_plate} เก็บเงินรอบนี้ไปแล้ว (สลิป {dup.slip_no}) — ไม่เก็บซ้ำ",
            )

    slip_no = _gen_slip_no(db, now)
    fee = float(payload.fee or 0)
    discount = max(0.0, min(fee, float(payload.discount or 0)))
    net_fee = max(0.0, fee - discount)
    row = ParkingTransaction(
        slip_no=slip_no,
        license_plate=payload.license_plate,
        vehicle_type=payload.vehicle_type,
        member_level=payload.member_level,
        entry_time=payload.entry_time,
        exit_time=payload.exit_time or now,
        duration_min=payload.duration_min,
        fee=fee,
        discount=discount,
        net_fee=net_fee,
        stamp_code=payload.stamp_code,
        stamp_name=payload.stamp_name,
        received=payload.received,
        note=payload.note,
        paid_by=user.username,
        shift=getattr(user, "active_shift", None) or "day",
        entry_event_id=entry_event_id,
        exit_event_id=exit_event_id,
        created_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    # ป้าย LED "ค่าจอด" — ยิงหลังคิดเงินเสร็จเท่านั้น เพราะยอดจริงรู้ตอนนี้ (VIP/Member ไม่ผ่าน
    # จุดนี้เลย เพราะฝั่ง UI ข้าม popup คิดเงินให้ไปแล้ว — ดู _modalKind ใน app.js)
    # ป้าย LED มีเฉพาะกล้อง Hikvision — ยี่ห้ออื่นข้าม (ดู app/services/camera_vendor.py)
    exit_cfg = _find_exit_camera_cfg(db, payload.license_plate)
    if exit_cfg and camera_vendor.current_vendor() == camera_vendor.VENDOR_HIKVISION:
        from app.services.hikvision_led import trigger_scene_async
        trigger_scene_async(exit_cfg, "temporary_out", {
            "plate": payload.license_plate,
            "fee": f"{net_fee:.0f}",
            "duration": _fmt_duration_short(payload.duration_min),
        })

    return {
        "ok": True, "slip_no": slip_no, "id": row.id,
        "fee": fee, "discount": discount, "net_fee": net_fee,
        "created_at": row.created_at.isoformat(),
    }


# ====================================================================
# ส่งยอดกะ (cash handover) — พนักงานเก็บเงินรวมบิลที่ยังไม่ส่ง แล้ว "ส่งยอด" ให้แอดมิน
# ====================================================================
def _txn_row(t: ParkingTransaction) -> dict:
    """แปลง ParkingTransaction -> แถวตารางสรุปค่าจอด (ใช้ทั้งหน้าเก็บเงิน + หน้า admin)"""
    return {
        "id": t.id,
        "slip_no": t.slip_no,
        "license_plate": t.license_plate,
        "member_level": t.member_level,
        "vehicle_type": t.vehicle_type,
        "entry_time": t.entry_time.isoformat() if t.entry_time else None,
        "exit_time": t.exit_time.isoformat() if t.exit_time else None,
        "duration_min": int(t.duration_min or 0),
        "fee": float(t.fee or 0),
        "discount": float(t.discount or 0),
        "net_fee": float(t.net_fee or 0),
    }


def _summarize(txns: list[ParkingTransaction]) -> dict:
    return {
        "count": len(txns),
        "total_fee": sum(float(t.fee or 0) for t in txns),
        "total_discount": sum(float(t.discount or 0) for t in txns),
        "total_net": sum(float(t.net_fee or 0) for t in txns),
    }


@router.get("/my-shift")
def my_shift(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """บิลที่ตัวเองเก็บเงินไว้และ "ยังไม่ส่งยอด" (กะที่กำลังเปิดอยู่) + สรุปยอด"""
    txns = (
        db.query(ParkingTransaction)
        .filter(
            ParkingTransaction.paid_by == user.username,
            ParkingTransaction.shift_submission_id.is_(None),
        )
        .order_by(ParkingTransaction.created_at)
        .all()
    )
    return {
        "shift": getattr(user, "active_shift", None) or "day",
        "rows": [_txn_row(t) for t in txns],
        **_summarize(txns),
    }


@router.post("/submit-shift")
def submit_shift(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """ส่งยอด: รวมบิลที่ยังไม่ส่งของตัวเองเป็น 1 ชุด (ShiftSubmission) ให้แอดมินตรวจ"""
    txns = (
        db.query(ParkingTransaction)
        .filter(
            ParkingTransaction.paid_by == user.username,
            ParkingTransaction.shift_submission_id.is_(None),
        )
        .order_by(ParkingTransaction.created_at)
        .all()
    )
    if not txns:
        raise HTTPException(400, "ไม่มีรายการที่ยังไม่ส่ง — ยังไม่มียอดให้ส่ง")

    s = _summarize(txns)
    sub = ShiftSubmission(
        submitted_by=user.username,
        submitted_name=getattr(user, "full_name", None),
        shift=getattr(user, "active_shift", None) or "day",
        count=s["count"],
        total_fee=s["total_fee"],
        total_discount=s["total_discount"],
        total_net=s["total_net"],
        period_start=txns[0].created_at,
        period_end=txns[-1].created_at,
        created_at=datetime.utcnow(),
    )
    db.add(sub)
    db.flush()  # ให้ได้ sub.id ก่อนผูกบิล
    for t in txns:
        t.shift_submission_id = sub.id
    db.commit()
    db.refresh(sub)
    return {
        "ok": True,
        "id": sub.id,
        "count": sub.count,
        "total_net": sub.total_net,
        "created_at": sub.created_at.isoformat(),
    }


@router.get("/shift-submissions")
def list_shift_submissions(
    start: datetime | None = Query(None),
    end: datetime | None = Query(None),
    limit: int = Query(500, le=5000),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """ลิสต์การส่งยอด — แอดมินเห็นทั้งหมด (เมนู 'สรุปยอดรายการ')
    พนักงาน (role=user) เห็นเฉพาะของตัวเอง (เมนู 'ปิดกะ' — ดูประวัติที่เคยส่งไปแล้ว)
    """
    q = db.query(ShiftSubmission)
    if getattr(user, "role", "user") != "admin":
        q = q.filter(ShiftSubmission.submitted_by == user.username)
    if start:
        q = q.filter(ShiftSubmission.created_at >= start)
    if end:
        q = q.filter(ShiftSubmission.created_at <= end)
    rows = q.order_by(desc(ShiftSubmission.created_at)).limit(limit).all()
    items = [
        {
            "id": r.id,
            "submitted_by": r.submitted_by,
            "submitted_name": r.submitted_name,
            "shift": r.shift or "day",
            "count": int(r.count or 0),
            "total_fee": float(r.total_fee or 0),
            "total_discount": float(r.total_discount or 0),
            "total_net": float(r.total_net or 0),
            "period_start": r.period_start.isoformat() if r.period_start else None,
            "period_end": r.period_end.isoformat() if r.period_end else None,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
    return {
        "items": items,
        "grand_count": sum(i["count"] for i in items),
        "grand_net": sum(i["total_net"] for i in items),
    }


@router.get("/shift-submissions/{sub_id}")
def get_shift_submission(
    sub_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """รายละเอียดการส่งยอด 1 ชุด — ตารางบิลที่ รปภ. ส่งมาในกะนั้น
    พนักงานเปิดดูได้เฉพาะรายการที่ตัวเองส่ง (กันเห็นยอดของ รปภ. คนอื่น)
    """
    sub = db.query(ShiftSubmission).filter(ShiftSubmission.id == sub_id).first()
    if not sub:
        raise HTTPException(404, "ไม่พบรายการส่งยอด")
    if getattr(user, "role", "user") != "admin" and sub.submitted_by != user.username:
        raise HTTPException(403, "ดูรายการส่งยอดของคนอื่นไม่ได้")
    txns = (
        db.query(ParkingTransaction)
        .filter(ParkingTransaction.shift_submission_id == sub_id)
        .order_by(ParkingTransaction.created_at)
        .all()
    )
    return {
        "id": sub.id,
        "submitted_by": sub.submitted_by,
        "submitted_name": sub.submitted_name,
        "shift": sub.shift or "day",
        "count": int(sub.count or 0),
        "total_fee": float(sub.total_fee or 0),
        "total_discount": float(sub.total_discount or 0),
        "total_net": float(sub.total_net or 0),
        "created_at": sub.created_at.isoformat(),
        "rows": [_txn_row(t) for t in txns],
    }


@router.get("/receipts", response_model=list[TransactionOut])
def lookup_receipts(
    plate: str | None = Query(None, description="ค้นด้วยทะเบียน (บางส่วน)"),
    slip: str | None = Query(None, description="ค้นด้วยเลขที่ใบเสร็จ"),
    limit: int = Query(30, le=200),
    _: User = Depends(get_current_user),   # รปภ./พนักงาน เปิดดูได้ (พิมพ์ใบเสร็จย้อนหลัง)
    db: Session = Depends(get_db),
):
    """ค้นใบเสร็จย้อนหลัง (สำหรับพิมพ์ซ้ำ กรณีกระดาษติด/ลูกค้าขอ) — คืนข้อมูลเดิมไม่คำนวณใหม่"""
    q = db.query(ParkingTransaction)
    if plate:
        q = q.filter(ParkingTransaction.license_plate.like(f"%{plate.strip()}%"))
    if slip:
        q = q.filter(ParkingTransaction.slip_no.like(f"%{slip.strip()}%"))
    return q.order_by(desc(ParkingTransaction.created_at)).limit(limit).all()


@router.get("/transactions", response_model=list[TransactionOut])
def list_transactions(
    start: datetime | None = Query(None),
    end: datetime | None = Query(None),
    limit: int = Query(200, le=2000),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    q = db.query(ParkingTransaction)
    if start:
        q = q.filter(ParkingTransaction.created_at >= start)
    if end:
        q = q.filter(ParkingTransaction.created_at <= end)
    return q.order_by(desc(ParkingTransaction.created_at)).limit(limit).all()


@router.get("/shift-report")
def shift_report(
    start: datetime | None = Query(None),
    end: datetime | None = Query(None),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """รายงานยอดเก็บเงินแยกตามวันที่ + กะ (day/night) ให้ admin ตรวจสอบ"""
    day = func.date(ParkingTransaction.created_at)
    q = db.query(
        day.label("date"),
        ParkingTransaction.shift.label("shift"),
        func.count(ParkingTransaction.id).label("count"),
        func.coalesce(func.sum(ParkingTransaction.net_fee), 0).label("total_fee"),
    )
    if start:
        q = q.filter(ParkingTransaction.created_at >= start)
    if end:
        q = q.filter(ParkingTransaction.created_at <= end)
    rows = (
        q.group_by(day, ParkingTransaction.shift)
        .order_by(desc(day))
        .all()
    )
    items = [
        {
            "date": r.date,
            "shift": r.shift or "day",
            "count": int(r.count),
            "total_fee": float(r.total_fee or 0),
        }
        for r in rows
    ]
    return {
        "items": items,
        "grand_count": sum(i["count"] for i in items),
        "grand_fee": sum(i["total_fee"] for i in items),
    }


@router.get("/revenue")
def revenue_summary(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """สรุปรายได้: วันนี้ / รวมทั้งหมด / จำนวนใบ"""
    start = datetime.combine(datetime.now().date(), time.min)
    today_fee = db.query(func.coalesce(func.sum(ParkingTransaction.net_fee), 0)).filter(
        ParkingTransaction.created_at >= start
    ).scalar() or 0
    today_count = db.query(func.count(ParkingTransaction.id)).filter(
        ParkingTransaction.created_at >= start
    ).scalar() or 0
    total_fee = db.query(func.coalesce(func.sum(ParkingTransaction.net_fee), 0)).scalar() or 0
    total_count = db.query(func.count(ParkingTransaction.id)).scalar() or 0
    return {
        "today_fee": float(today_fee),
        "today_count": int(today_count),
        "total_fee": float(total_fee),
        "total_count": int(total_count),
    }


# ====================================================================
# รายงานรายเดือน — ยอดเงิน, รถเข้า, รถออก, แยกเป็นเดือน
# ====================================================================
THAI_MONTHS = [
    "", "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
    "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม",
]


@router.get("/monthly-report")
def monthly_report(
    year: int | None = Query(None, description="ปี ค.ศ. — default = ปีปัจจุบัน"),
    months: int = Query(12, ge=1, le=36, description="จำนวนเดือนย้อนหลังจากเดือนล่าสุด (ใช้เมื่อไม่ส่ง year)"),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """รายงานยอดค่าจอดรายเดือน — สำหรับหน้า Reports admin
    คืน: เดือน, ยอดเงิน, จำนวนรายการ, รถเข้า, รถออก
    - ถ้าส่ง year → คืน 12 เดือนของปีนั้น
    - ถ้าไม่ส่ง year → คืน N เดือนย้อนหลัง (default 12)
    """
    now = datetime.now()

    # คำนวณช่วงเดือนที่จะ report
    month_keys: list[tuple[int, int]] = []  # [(year, month), ...]
    if year:
        for m in range(1, 13):
            month_keys.append((year, m))
    else:
        y, m = now.year, now.month
        buf: list[tuple[int, int]] = []
        for _i in range(months):
            buf.append((y, m))
            m -= 1
            if m == 0:
                m = 12
                y -= 1
        month_keys = list(reversed(buf))

    period_start = datetime(month_keys[0][0], month_keys[0][1], 1)
    last_y, last_m = month_keys[-1]
    if last_m == 12:
        period_end = datetime(last_y + 1, 1, 1)
    else:
        period_end = datetime(last_y, last_m + 1, 1)

    # 1) aggregate รายได้/จำนวนใบ จาก parking_transactions
    fee_rows = (
        db.query(
            func.strftime("%Y-%m", ParkingTransaction.created_at).label("ym"),
            func.count(ParkingTransaction.id).label("count"),
            func.coalesce(func.sum(ParkingTransaction.net_fee), 0).label("total_fee"),
        )
        .filter(
            ParkingTransaction.created_at >= period_start,
            ParkingTransaction.created_at < period_end,
        )
        .group_by("ym")
        .all()
    )
    fee_map = {r.ym: (int(r.count), float(r.total_fee or 0)) for r in fee_rows}

    # 2) aggregate รถเข้า/ออก จาก anpr_events (ตาม CAMERA_DIRECTION)
    in_keys = [k for k, d in CAMERA_DIRECTION.items() if d == "in"]
    out_keys = [k for k, d in CAMERA_DIRECTION.items() if d == "out"]

    in_rows = (
        db.query(
            func.strftime("%Y-%m", AnprEvent.event_time).label("ym"),
            func.count(AnprEvent.id).label("count"),
        )
        .filter(
            AnprEvent.event_time >= period_start,
            AnprEvent.event_time < period_end,
            AnprEvent.camera_key.in_(in_keys),
        )
        .group_by("ym")
        .all()
    ) if in_keys else []

    out_rows = (
        db.query(
            func.strftime("%Y-%m", AnprEvent.event_time).label("ym"),
            func.count(AnprEvent.id).label("count"),
        )
        .filter(
            AnprEvent.event_time >= period_start,
            AnprEvent.event_time < period_end,
            AnprEvent.camera_key.in_(out_keys),
        )
        .group_by("ym")
        .all()
    ) if out_keys else []

    in_map = {r.ym: int(r.count) for r in in_rows}
    out_map = {r.ym: int(r.count) for r in out_rows}

    # 3) compose response
    items = []
    grand_count = 0
    grand_fee = 0.0
    grand_in = 0
    grand_out = 0
    for y, m in month_keys:
        ym = f"{y:04d}-{m:02d}"
        count, fee = fee_map.get(ym, (0, 0.0))
        cars_in = in_map.get(ym, 0)
        cars_out = out_map.get(ym, 0)
        items.append({
            "year": y,
            "month": m,
            "month_key": ym,
            "month_th": f"{THAI_MONTHS[m]} {y + 543}",  # พ.ศ.
            "month_en": f"{datetime(y, m, 1):%b %Y}",
            "count": count,
            "total_fee": fee,
            "cars_in": cars_in,
            "cars_out": cars_out,
        })
        grand_count += count
        grand_fee += fee
        grand_in += cars_in
        grand_out += cars_out

    return {
        "generated_at": now.isoformat(),
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "items": items,
        "grand_count": grand_count,
        "grand_fee": grand_fee,
        "grand_in": grand_in,
        "grand_out": grand_out,
    }


@router.get("/yearly-report")
def yearly_report(
    years: int = Query(5, ge=1, le=20, description="จำนวนปีย้อนหลัง (รวมปีปัจจุบัน)"),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """รายงานยอดค่าจอดรายปี — ยอดเงิน, จำนวนใบ, รถเข้า, รถออก แยกตามปี"""
    now = datetime.now()
    year_keys = list(range(now.year - years + 1, now.year + 1))
    period_start = datetime(year_keys[0], 1, 1)
    period_end = datetime(year_keys[-1] + 1, 1, 1)

    fee_rows = (
        db.query(
            func.strftime("%Y", ParkingTransaction.created_at).label("y"),
            func.count(ParkingTransaction.id).label("count"),
            func.coalesce(func.sum(ParkingTransaction.net_fee), 0).label("total_fee"),
        )
        .filter(
            ParkingTransaction.created_at >= period_start,
            ParkingTransaction.created_at < period_end,
        )
        .group_by("y")
        .all()
    )
    fee_map = {r.y: (int(r.count), float(r.total_fee or 0)) for r in fee_rows}

    in_keys = [k for k, d in CAMERA_DIRECTION.items() if d == "in"]
    out_keys = [k for k, d in CAMERA_DIRECTION.items() if d == "out"]

    def _count_by_year(keys):
        if not keys:
            return {}
        rows = (
            db.query(
                func.strftime("%Y", AnprEvent.event_time).label("y"),
                func.count(AnprEvent.id).label("count"),
            )
            .filter(
                AnprEvent.event_time >= period_start,
                AnprEvent.event_time < period_end,
                AnprEvent.camera_key.in_(keys),
            )
            .group_by("y")
            .all()
        )
        return {r.y: int(r.count) for r in rows}

    in_map = _count_by_year(in_keys)
    out_map = _count_by_year(out_keys)

    items = []
    grand_count = grand_fee = grand_in = grand_out = 0
    for y in year_keys:
        ys = f"{y:04d}"
        count, fee = fee_map.get(ys, (0, 0.0))
        cars_in = in_map.get(ys, 0)
        cars_out = out_map.get(ys, 0)
        items.append({
            "year": y,
            "year_th": y + 543,  # พ.ศ.
            "count": count,
            "total_fee": fee,
            "cars_in": cars_in,
            "cars_out": cars_out,
        })
        grand_count += count
        grand_fee += fee
        grand_in += cars_in
        grand_out += cars_out

    return {
        "generated_at": now.isoformat(),
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "items": items,
        "grand_count": grand_count,
        "grand_fee": grand_fee,
        "grand_in": grand_in,
        "grand_out": grand_out,
    }


# ====================================================================
# รายงานตามตราประทับ (สำหรับร้านพันธมิตรในลานจอด) — แยก วัน/เดือน/ปี + เลือกตรา
# ====================================================================
@router.get("/stamp-report")
def stamp_report(
    granularity: str = Query("month", description="day | month | year"),
    date: str | None = Query(None, description="YYYY-MM-DD (สำหรับรายวัน)"),
    year: int | None = Query(None, description="ปี ค.ศ. (รายเดือน/รายปี)"),
    month: int | None = Query(None, ge=1, le=12, description="เดือน (รายเดือน)"),
    stamp_code: str | None = Query(None, description="รหัสตราประทับ — ว่าง/all = ทุกตรา"),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """รายงานการจอดที่ใช้ตราประทับ — แตกรายละเอียดรายคัน (ทะเบียน/เวลาเข้า-ออก/ค่าจอด)
    + ยอดรวม + สรุปตามช่วง ให้ร้านเข้าใจง่าย ปริ้นแนบโลโก้ตราได้
    """
    now = datetime.now()
    g = (granularity or "month").lower()
    if g not in ("day", "month", "year"):
        g = "month"

    if g == "day":
        try:
            d = datetime.strptime(date, "%Y-%m-%d") if date else now
        except ValueError:
            d = now
        period_start = datetime(d.year, d.month, d.day)
        period_end = period_start + timedelta(days=1)
        period_label = f"{d.day} {THAI_MONTHS[d.month]} {d.year + 543}"
    elif g == "year":
        y = year or now.year
        period_start = datetime(y, 1, 1)
        period_end = datetime(y + 1, 1, 1)
        period_label = f"ปี {y + 543}"
    else:  # month
        y = year or now.year
        m = month or now.month
        period_start = datetime(y, m, 1)
        period_end = datetime(y + 1, 1, 1) if m == 12 else datetime(y, m + 1, 1)
        period_label = f"{THAI_MONTHS[m]} {y + 543}"

    q = db.query(ParkingTransaction).filter(
        ParkingTransaction.created_at >= period_start,
        ParkingTransaction.created_at < period_end,
        ParkingTransaction.stamp_code.isnot(None),
        ParkingTransaction.stamp_code != "",
    )
    code = (stamp_code or "").strip()
    if code and code.lower() != "all":
        q = q.filter(ParkingTransaction.stamp_code == code)
    txns = q.order_by(ParkingTransaction.created_at).all()

    rows = []
    grand = {"count": 0, "total_fee": 0.0, "total_discount": 0.0,
             "total_net": 0.0, "total_duration_min": 0}
    buckets: dict[str, dict] = {}
    for t in txns:
        fee = float(t.fee or 0)
        disc = float(t.discount or 0)
        net = float(t.net_fee or 0)
        dur = int(t.duration_min or 0)
        rows.append({
            "slip_no": t.slip_no,
            "license_plate": t.license_plate,
            "vehicle_type": t.vehicle_type,
            "member_level": t.member_level,
            "entry_time": t.entry_time.isoformat() if t.entry_time else None,
            "exit_time": t.exit_time.isoformat() if t.exit_time else None,
            "duration_min": dur,
            "fee": fee, "discount": disc, "net_fee": net,
            "received": float(t.received) if t.received is not None else None,
            "stamp_code": t.stamp_code, "stamp_name": t.stamp_name,
            "created_at": t.created_at.isoformat(), "paid_by": t.paid_by,
        })
        grand["count"] += 1
        grand["total_fee"] += fee
        grand["total_discount"] += disc
        grand["total_net"] += net
        grand["total_duration_min"] += dur

        # สรุปตามช่วง: รายวัน->ตามตรา, รายเดือน->ตามวัน, รายปี->ตามเดือน
        if g == "day":
            key, label = (t.stamp_code or "-"), f"{t.stamp_code} · {t.stamp_name or ''}"
        elif g == "month":
            key, label = f"{t.created_at.day:02d}", f"{t.created_at.day} {THAI_MONTHS[t.created_at.month]}"
        else:
            key, label = f"{t.created_at.month:02d}", THAI_MONTHS[t.created_at.month]
        b = buckets.setdefault(key, {"key": key, "label": label, "count": 0,
                                     "total_fee": 0.0, "total_discount": 0.0,
                                     "total_net": 0.0, "total_duration_min": 0})
        b["count"] += 1
        b["total_fee"] += fee
        b["total_discount"] += disc
        b["total_net"] += net
        b["total_duration_min"] += dur

    summary = [buckets[k] for k in sorted(buckets.keys())]

    stamp_meta = None
    if code and code.lower() != "all":
        s = db.query(Stamp).filter(Stamp.code == code).first()
        if s:
            stamp_meta = {"code": s.code, "short_name": s.short_name,
                          "full_name": s.full_name, "free_hours": s.free_hours,
                          "logo_path": s.logo_path}

    return {
        "generated_at": now.isoformat(),
        "granularity": g,
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "period_label": period_label,
        "stamp_code": code or "all",
        "stamp": stamp_meta,
        "rows": rows,
        "summary": summary,
        "grand": grand,
    }
