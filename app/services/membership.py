"""
Membership status helper — เช็คสถานะการชำระเงินรายเดือนของสมาชิก
==================================================================
- กฎ: ถ้า latest paid period < เดือนปัจจุบัน → ค้างชำระ → ระบบลด level เป็น visitor
- ใช้ใน cashier._member_level เพื่อ auto downgrade
- ใช้ในหน้าค้างชำระ admin
"""
from __future__ import annotations

from datetime import datetime
from typing import Iterable

from sqlalchemy import desc, func
from sqlalchemy.orm import Session

from app.models import Member, MemberPayment, PlateList


def current_period(now: datetime | None = None) -> str:
    now = now or datetime.now()
    return f"{now.year:04d}-{now.month:02d}"


def _period_to_tuple(period: str) -> tuple[int, int]:
    """'2026-06' -> (2026, 6)"""
    try:
        y, m = period.split("-")
        return int(y), int(m)
    except (ValueError, AttributeError):
        return (0, 0)


def _months_between(start_period: str, end_period: str) -> int:
    """จำนวนเดือนจาก start ถึง end (รวมต้น-ปลาย ถ้า = 0)
    เช่น (2026-04, 2026-06) → 2
    """
    sy, sm = _period_to_tuple(start_period)
    ey, em = _period_to_tuple(end_period)
    return max(0, (ey - sy) * 12 + (em - sm))


def latest_paid_periods(db: Session, member_ids: Iterable[int]) -> dict[int, str]:
    """ดึง "งวดล่าสุดที่จ่ายแล้ว" ของหลายสมาชิกในคำสั่ง SQL เดียว (กัน N+1 query)
    ใช้คู่กับ get_payment_status(..., paid_through=...) ตอนวนลูปสมาชิกจำนวนมาก
    เช่น หน้ารายงานค้างชำระ — ไม่งั้นแต่ละคนจะยิง query แยกกัน (150 คน = 150 query)
    """
    ids = list(member_ids)
    if not ids:
        return {}
    rows = (
        db.query(MemberPayment.member_id, func.max(MemberPayment.period))
        .filter(MemberPayment.member_id.in_(ids))
        .group_by(MemberPayment.member_id)
        .all()
    )
    return {mid: period for mid, period in rows}


_UNSET = object()


def get_payment_status(db: Session, member: Member, monthly_fee: float = 0,
                       now: datetime | None = None, paid_through=_UNSET) -> dict:
    """คืนสถานะการชำระของสมาชิก 1 คน
    {
      "is_member": bool,                # member_type == "member"
      "current_period": "YYYY-MM",
      "paid_through": "YYYY-MM" | None, # งวดล่าสุดที่ชำระแล้ว
      "is_overdue": bool,
      "months_overdue": int,
      "owed_amount": float,             # months_overdue × monthly_fee
      "effective_level": "vip"|"member"|"visitor",   # หลัง downgrade
    }
    paid_through: ปกติปล่อยว่าง (ฟังก์ชันจะ query หาเอง) — แต่ถ้าวนลูปเรียกหลายคน (เช่น
    หน้ารายงานค้างชำระ) ให้ดึงด้วย latest_paid_periods() มาก่อนครั้งเดียวแล้วส่งมาที่นี่
    กันยิง query ซ้ำต่อคน (N+1) — ดูตัวอย่างใน payments.py::list_overdue()
    """
    cp = current_period(now)
    is_member_level = (member.member_type or "").lower() == "member"

    if paid_through is _UNSET:
        last = (
            db.query(MemberPayment)
            .filter(MemberPayment.member_id == member.id)
            .order_by(desc(MemberPayment.period))
            .first()
        )
        paid_through = last.period if last else None

    # คำนวณ overdue (เฉพาะ member level)
    is_overdue = False
    months_overdue = 0
    if is_member_level:
        if not paid_through:
            # ไม่เคยจ่ายเลย → ค้างตั้งแต่ created_at
            created_period = f"{member.created_at.year:04d}-{member.created_at.month:02d}"
            months_overdue = _months_between(created_period, cp) + 1
            is_overdue = True
        elif paid_through < cp:
            months_overdue = _months_between(paid_through, cp)
            is_overdue = months_overdue > 0
        else:
            months_overdue = 0
            is_overdue = False

    owed_amount = months_overdue * float(monthly_fee or 0)

    # effective level: member ที่ค้างจ่าย → downgrade เป็น visitor
    effective = (member.member_type or "visitor").lower()
    if is_overdue and effective == "member":
        effective = "visitor"

    return {
        "is_member": is_member_level,
        "current_period": cp,
        "paid_through": paid_through,
        "is_overdue": is_overdue,
        "months_overdue": months_overdue,
        "owed_amount": owed_amount,
        "effective_level": effective,
    }


def is_enforceable_overdue(ps: dict | None) -> bool:
    """overdue ที่ใช้ "ตัดสิทธิ์/ลดเป็น visitor/คิดเงินที่ตู้" จริง

    ต่างจาก ps["is_overdue"] (ใช้ลิสต์รายงานค้างชำระ — ไม่เคยจ่ายเลยก็นับว่าค้าง): ตรงนี้นับเฉพาะ
    สมาชิกที่ "เคยมีประวัติจ่าย" (paid_through ไม่ว่าง) แต่ขาดงวดล่าสุด เท่านั้น
    สมาชิกที่ไม่มี MemberPayment สักรายการ (เช่น import จาก Excel / ลานที่ไม่เก็บรายเดือนผ่านระบบ)
    ไม่ถือว่าค้าง — ไม่งั้นรถสมาชิกทั้งลานจะโดนลดเป็น visitor แล้วเด้งคิดเงินทุกคัน
    ปิดทั้งหมดได้ด้วย env ENFORCE_MEMBER_OVERDUE=0
    """
    from app.config import ENFORCE_MEMBER_OVERDUE

    if not ENFORCE_MEMBER_OVERDUE or not ps:
        return False
    return bool(ps.get("is_overdue")) and ps.get("paid_through") is not None


def get_plate_payment_status(db: Session, license_plate: str,
                             monthly_fee: float = 0,
                             now: datetime | None = None) -> dict | None:
    """ค้นจาก license_plate → PlateList → Member → status
    คืน None ถ้าป้ายไม่ผูกสมาชิก
    """
    plate = (
        db.query(PlateList)
        .filter(PlateList.license_plate == license_plate)
        .first()
    )
    if not plate or not plate.member_id:
        return None
    member = db.query(Member).filter(Member.id == plate.member_id).first()
    if not member:
        return None
    return get_payment_status(db, member, monthly_fee=monthly_fee, now=now)
