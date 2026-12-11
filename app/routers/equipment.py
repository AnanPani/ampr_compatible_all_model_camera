"""
Equipment / Repair log API (เมนู manual — ข้อ 8)
================================================
บันทึกแจ้งซ่อม/อุปกรณ์เสีย (กล้อง/ไม้กั้น/อื่น ๆ) — ดู/เพิ่ม/ปิดงาน/ลบ
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import EquipmentLog, User
from app.services.auth import get_current_user, require_admin

router = APIRouter(prefix="/api/equipment", tags=["equipment"])


class EquipmentLogIn(BaseModel):
    device: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=256)
    severity: str = Field(default="medium")  # low/medium/high
    note: str | None = None


class EquipmentLogOut(BaseModel):
    id: int
    device: str
    title: str
    severity: str
    status: str
    reported_by: str | None
    note: str | None
    created_at: datetime
    fixed_at: datetime | None

    class Config:
        from_attributes = True


@router.get("", response_model=list[EquipmentLogOut])
def list_logs(
    status: str | None = Query(None, description="open / fixed"),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(EquipmentLog)
    if status:
        q = q.filter(EquipmentLog.status == status)
    return q.order_by(desc(EquipmentLog.created_at)).limit(500).all()


@router.post("", response_model=EquipmentLogOut, status_code=201)
def create_log(
    payload: EquipmentLogIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """แจ้งอุปกรณ์เสีย — พนักงานทุก role แจ้งได้"""
    sev = payload.severity if payload.severity in ("low", "medium", "high") else "medium"
    row = EquipmentLog(
        device=payload.device.strip(),
        title=payload.title.strip(),
        severity=sev,
        status="open",
        reported_by=user.username,
        note=(payload.note or "").strip() or None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.patch("/{log_id}/status", response_model=EquipmentLogOut)
def set_status(
    log_id: int,
    status: str = Query(..., description="open / fixed"),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """ปิดงาน (fixed) หรือเปิดใหม่ (open)"""
    if status not in ("open", "fixed"):
        raise HTTPException(400, "status ต้องเป็น open หรือ fixed")
    row = db.query(EquipmentLog).filter(EquipmentLog.id == log_id).first()
    if not row:
        raise HTTPException(404, "ไม่พบรายการ")
    row.status = status
    row.fixed_at = datetime.utcnow() if status == "fixed" else None
    db.commit()
    db.refresh(row)
    return row


@router.delete("/{log_id}", status_code=204)
def delete_log(
    log_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(EquipmentLog).filter(EquipmentLog.id == log_id).first()
    if row:
        db.delete(row)
        db.commit()
