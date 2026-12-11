"""
Member payments + overdue management (admin)
=============================================
- GET  /api/admin/overdue                       → รายการสมาชิกค้างชำระ
- GET  /api/admin/members/{id}/payments         → ประวัติการชำระของสมาชิก
- POST /api/admin/members/{id}/payments         → บันทึกการชำระ
- DELETE /api/admin/members/{id}/payments/{pid} → ลบ payment record
"""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Member, MemberPayment, User
from app.services.auth import require_admin
from app.services.membership import (
    current_period, get_payment_status, latest_paid_periods,
)
from app.services.pricing import load_pricing

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["payments"])


# ----- Schemas -----
class PaymentIn(BaseModel):
    periods: list[str] = Field(..., description="งวดที่ชำระ (YYYY-MM) — รับได้หลายงวดในครั้งเดียว")
    amount_per_period: float | None = Field(None, description="ยอดเงินต่อ 1 งวด (ถ้าไม่ส่ง ใช้ค่าจอดรายเดือนจาก config)")
    slip_no: str | None = None
    note: str | None = None


class PaymentOut(BaseModel):
    id: int
    member_id: int
    period: str
    amount: float
    paid_at: datetime
    paid_by: str | None
    slip_no: str | None
    note: str | None

    class Config:
        from_attributes = True


def _monthly_fee_for(db: Session, member: Member) -> float:
    """หาค่าจอดรายเดือนของสมาชิก จาก pricing_config
    ใช้ค่าของ "car" เป็นหลัก (ส่วนใหญ่ระดับสมาชิก = ใช้รถยนต์)
    """
    config = load_pricing(db)
    # default fallback
    rule = (config.get("car") or {}).get("member") or {}
    return float(rule.get("monthly_fee") or 0)


# ====================================================================
# GET /api/admin/overdue — รายการสมาชิกค้างชำระ
# ====================================================================
@router.get("/overdue")
def list_overdue(
    only_overdue: bool = Query(True, description="true = เฉพาะค้างจริง, false = ทุกสมาชิก member level"),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """รายการสมาชิกค้างชำระ + ยอดค้าง"""
    monthly_fee_car = float(((load_pricing(db).get("car") or {}).get("member") or {}).get("monthly_fee") or 0)

    members = (
        db.query(Member)
        .filter(Member.member_type == "member", Member.is_active == True)  # noqa: E712
        .order_by(Member.code)
        .all()
    )
    # ดึง "งวดล่าสุดที่จ่ายแล้ว" ของทุกคนในคำสั่งเดียว (กัน N+1 — เดิมยิง query แยกทีละคน
    # ในลูปข้างล่าง ช้ามากตอนสมาชิกเยอะ เช่น 150+ คน)
    paid_map = latest_paid_periods(db, [m.id for m in members])

    items = []
    summary = {"total_members": 0, "overdue_count": 0, "total_owed": 0.0}
    for m in members:
        ps = get_payment_status(db, m, monthly_fee=monthly_fee_car,
                                 paid_through=paid_map.get(m.id))
        summary["total_members"] += 1
        if ps["is_overdue"]:
            summary["overdue_count"] += 1
            summary["total_owed"] += ps["owed_amount"]
        if only_overdue and not ps["is_overdue"]:
            continue
        items.append({
            "id": m.id,
            "code": m.code,
            "full_name": m.full_name,
            "room": m.room,
            "phone": m.phone,
            "member_type": m.member_type,
            "current_period": ps["current_period"],
            "paid_through": ps["paid_through"],
            "months_overdue": ps["months_overdue"],
            "owed_amount": ps["owed_amount"],
            "is_overdue": ps["is_overdue"],
            "effective_level": ps["effective_level"],
            "monthly_fee": monthly_fee_car,
        })

    return {
        "monthly_fee": monthly_fee_car,
        "summary": summary,
        "items": items,
    }


# ====================================================================
# GET /api/admin/members/{id}/payments — ประวัติการชำระ
# ====================================================================
@router.get("/members/{member_id}/payments", response_model=list[PaymentOut])
def list_payments(
    member_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if not db.query(Member).filter(Member.id == member_id).first():
        raise HTTPException(404, "ไม่พบสมาชิก")
    return (
        db.query(MemberPayment)
        .filter(MemberPayment.member_id == member_id)
        .order_by(desc(MemberPayment.period))
        .all()
    )


# ====================================================================
# POST /api/admin/members/{id}/payments — บันทึกการชำระ (รับหลายงวด)
# ====================================================================
@router.post("/members/{member_id}/payments")
def create_payment(
    member_id: int,
    payload: PaymentIn,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(404, "ไม่พบสมาชิก")

    amount = payload.amount_per_period
    if amount is None:
        amount = _monthly_fee_for(db, member)

    saved = []
    skipped = []
    now = datetime.utcnow()
    for period in payload.periods:
        period = period.strip()
        if len(period) != 7 or period[4] != "-":
            raise HTTPException(400, f"รูปแบบงวดไม่ถูก: '{period}' — ต้องเป็น YYYY-MM")
        # ห้าม duplicate
        exists = (
            db.query(MemberPayment)
            .filter(MemberPayment.member_id == member_id, MemberPayment.period == period)
            .first()
        )
        if exists:
            skipped.append(period)
            continue
        row = MemberPayment(
            member_id=member_id,
            period=period,
            amount=float(amount),
            paid_at=now,
            paid_by=user.username,
            slip_no=payload.slip_no,
            note=payload.note,
        )
        db.add(row)
        saved.append(period)
    db.commit()

    logger.info(
        "Payment recorded for member %s by %s — saved=%s skipped=%s",
        member.code, user.username, saved, skipped,
    )
    # auto-sync trust list — ถ้าสมาชิกเคยค้างชำระอยู่ (ถูกถอดออกจากกล้อง) พอเพิ่งบันทึกจ่ายเสร็จ
    # ต้อง sync กลับเข้ากล้องทันที ให้เปิดไม้กั้นได้เลย ไม่ต้องรอรอบ 15 นาที
    if saved:
        from app.services.camera_vendor import trigger_trust_list_sync_async as trigger_sync_async
        trigger_sync_async()
    # คืน status ใหม่หลังบันทึก
    ps = get_payment_status(db, member, monthly_fee=_monthly_fee_for(db, member))
    return {
        "ok": True,
        "saved_periods": saved,
        "skipped_periods": skipped,
        "amount_per_period": float(amount),
        "total_paid": float(amount) * len(saved),
        "status": ps,
    }


# ====================================================================
# DELETE /api/admin/members/{id}/payments/{payment_id} — ลบ payment
# ====================================================================
@router.delete("/members/{member_id}/payments/{payment_id}")
def delete_payment(
    member_id: int,
    payment_id: int,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = (
        db.query(MemberPayment)
        .filter(MemberPayment.id == payment_id, MemberPayment.member_id == member_id)
        .first()
    )
    if not row:
        raise HTTPException(404, "ไม่พบรายการชำระ")
    db.delete(row)
    db.commit()
    logger.info("Payment %d (period=%s) deleted by %s", payment_id, row.period, user.username)
    # auto-sync trust list — ลบ payment แล้วอาจทำให้สมาชิกกลายเป็นค้างชำระ ต้องถอดออกจากกล้อง
    from app.services.camera_vendor import trigger_trust_list_sync_async as trigger_sync_async
    trigger_sync_async()
    return {"ok": True}
