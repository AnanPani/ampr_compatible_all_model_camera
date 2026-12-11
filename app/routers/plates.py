"""
Allow/Block list CRUD (admin only)
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import PlateList, User
from app.schemas import PlateListIn, PlateListOut
from app.services.auth import require_admin

router = APIRouter(prefix="/api/plates", tags=["plates"])


@router.get("", response_model=list[PlateListOut])
def list_plates(
    list_type: str | None = Query(None, description="allow / block"),
    vehicle_type: str | None = Query(None, description="car / motorcycle"),
    search: str | None = Query(None, description="search license plate"),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    q = db.query(PlateList)
    if list_type:
        q = q.filter(PlateList.list_type == list_type)
    if vehicle_type:
        q = q.filter(PlateList.vehicle_type == vehicle_type)
    if search:
        q = q.filter(PlateList.license_plate.like(f"%{search}%"))
    return q.order_by(PlateList.created_at.desc()).all()


@router.get("/{plate_id}", response_model=PlateListOut)
def get_plate(
    plate_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(PlateList).filter(PlateList.id == plate_id).first()
    if not row:
        raise HTTPException(404, "Not found")
    return row


@router.post("", response_model=PlateListOut)
def create_plate(
    payload: PlateListIn,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    existing = db.query(PlateList).filter(
        PlateList.license_plate == payload.license_plate
    ).first()
    if existing:
        raise HTTPException(400, "ป้ายทะเบียนนี้มีอยู่แล้ว")
    row = PlateList(**payload.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.put("/{plate_id}", response_model=PlateListOut)
def update_plate(
    plate_id: int,
    payload: PlateListIn,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(PlateList).filter(PlateList.id == plate_id).first()
    if not row:
        raise HTTPException(404, "Not found")
    # ป้องกัน duplicate ตอนเปลี่ยนป้าย
    if payload.license_plate != row.license_plate:
        dup = db.query(PlateList).filter(
            PlateList.license_plate == payload.license_plate
        ).first()
        if dup:
            raise HTTPException(400, "ป้ายทะเบียนนี้มีอยู่แล้ว")
    for k, v in payload.model_dump().items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return row


@router.delete("/{plate_id}")
def delete_plate(
    plate_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(PlateList).filter(PlateList.id == plate_id).first()
    if not row:
        raise HTTPException(404, "Not found")
    db.delete(row)
    db.commit()
    return {"ok": True}
