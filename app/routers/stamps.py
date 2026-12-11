"""
Stamp (ตราประทับ) CRUD — admin จัดการรหัส/ชื่อ/ชั่วโมงจอดฟรี
================================================================
ใช้ในแคชเชียร์ตอนเก็บเงิน — เลือกตราประทับจาก dropdown แทนการติ๊ก toggle
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import SNAPSHOT_DIR
from app.database import get_db
from app.models import Stamp, User
from app.services.auth import get_current_user, require_admin

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin/stamps", tags=["stamps"])

# โลโก้ตราประทับเก็บที่ static/stamp_logos
LOGO_DIR = Path(SNAPSHOT_DIR).parent / "stamp_logos"
LOGO_DIR.mkdir(parents=True, exist_ok=True)


# ----- Schemas -----
class StampIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=16)
    short_name: str = Field(..., min_length=1, max_length=64)
    full_name: str = Field(..., min_length=1, max_length=256)
    free_hours: float = Field(1.0, ge=0)
    is_active: bool = True
    note: str | None = None


class StampUpdate(BaseModel):
    code: str | None = Field(None, min_length=1, max_length=16)
    short_name: str | None = Field(None, min_length=1, max_length=64)
    full_name: str | None = Field(None, min_length=1, max_length=256)
    free_hours: float | None = Field(None, ge=0)
    is_active: bool | None = None
    note: str | None = None


class StampOut(BaseModel):
    id: int
    code: str
    short_name: str
    full_name: str
    free_hours: float
    is_active: bool
    note: str | None = None
    logo_path: str | None = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ----- Endpoints -----
@router.get("", response_model=list[StampOut])
def list_stamps(
    active_only: bool = Query(False),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(Stamp)
    if active_only:
        q = q.filter(Stamp.is_active == True)  # noqa: E712
    return q.order_by(Stamp.code).all()


@router.post("", response_model=StampOut)
def create_stamp(
    payload: StampIn,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    code = payload.code.strip()
    if db.query(Stamp).filter(Stamp.code == code).first():
        raise HTTPException(400, f"รหัสตราประทับ '{code}' มีอยู่แล้ว")
    row = Stamp(**{**payload.model_dump(), "code": code})
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info("Stamp created: %s - %s", row.code, row.short_name)
    return row


@router.get("/{stamp_id}", response_model=StampOut)
def get_stamp(
    stamp_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    row = db.query(Stamp).filter(Stamp.id == stamp_id).first()
    if not row:
        raise HTTPException(404, "ไม่พบตราประทับ")
    return row


@router.put("/{stamp_id}", response_model=StampOut)
def update_stamp(
    stamp_id: int,
    payload: StampUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(Stamp).filter(Stamp.id == stamp_id).first()
    if not row:
        raise HTTPException(404, "ไม่พบตราประทับ")
    update = payload.model_dump(exclude_unset=True)
    if "code" in update and update["code"] != row.code:
        if db.query(Stamp).filter(Stamp.code == update["code"]).first():
            raise HTTPException(400, f"รหัสตราประทับ '{update['code']}' มีอยู่แล้ว")
    for k, v in update.items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    logger.info("Stamp updated: %s", row.code)
    return row


@router.post("/{stamp_id}/logo")
async def upload_stamp_logo(
    stamp_id: int,
    file: UploadFile = File(...),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """อัปโหลดรูปตราประทับ/โลโก้ร้าน — แสดงด้านบนหน้าปริ้นรายงาน"""
    row = db.query(Stamp).filter(Stamp.id == stamp_id).first()
    if not row:
        raise HTTPException(404, "ไม่พบตราประทับ")
    if file.content_type and not file.content_type.startswith("image/"):
        raise HTTPException(400, "ต้องเป็นไฟล์รูปภาพเท่านั้น")
    ext = (Path(file.filename or "").suffix or ".png").lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".png"
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(400, "ไฟล์ใหญ่เกิน 5MB")
    fname = f"stamp_{stamp_id}_{uuid.uuid4().hex[:8]}{ext}"
    (LOGO_DIR / fname).write_bytes(content)
    # ลบรูปเก่า
    if row.logo_path:
        try:
            (Path(__file__).resolve().parents[1] / row.logo_path.lstrip("/")).unlink(missing_ok=True)
        except Exception:
            pass
    row.logo_path = f"/static/stamp_logos/{fname}"
    db.commit()
    return {"ok": True, "logo_path": row.logo_path}


@router.delete("/{stamp_id}")
def delete_stamp(
    stamp_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(Stamp).filter(Stamp.id == stamp_id).first()
    if not row:
        raise HTTPException(404, "ไม่พบตราประทับ")
    db.delete(row)
    db.commit()
    logger.info("Stamp deleted: %s", row.code)
    return {"ok": True}
