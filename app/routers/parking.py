"""
Parking lot status API
======================
- /api/parking/status      -> capacity, occupied (car/motorcycle), available
- /api/parking/capacity    -> GET/PUT capacity (admin)
- /api/parking/inside      -> list ของรถที่ "ยังจอดอยู่" (last event = ขาเข้า)

หลักการนับ:
- รถยังอยู่ในลาน = ป้ายทะเบียนที่ event ล่าสุด มาจากกล้องขาเข้า (car_entry, mc_entry)
- ออกไปแล้ว = event ล่าสุดมาจากกล้องขาออก (car_exit, mc_exit)
- คำนวณจาก anpr_events ตรง ๆ ไม่ต้องมีตาราง session
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from datetime import datetime

from app.config import CAMERA_DIRECTION, CAMERA_VEHICLE_TYPE
from app.database import get_db
from app.models import AnprEvent, PlateList, SystemSetting, User
from app.services.auth import get_current_user, require_admin

router = APIRouter(prefix="/api/parking", tags=["parking"])

DEFAULT_CAR_CAPACITY = 100
DEFAULT_MC_CAPACITY = 50


# --------------------------------------------------------------------
class CapacityIn(BaseModel):
    car_capacity: int = Field(ge=0, le=100000)
    mc_capacity: int = Field(ge=0, le=100000)


# --------------------------------------------------------------------
def _get_int_setting(db: Session, key: str, default: int) -> int:
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if not row:
        return default
    try:
        return int(row.value)
    except (TypeError, ValueError):
        return default


def _set_setting(db: Session, key: str, value: str):
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if row:
        row.value = value
    else:
        db.add(SystemSetting(key=key, value=value))


def _count_inside(db: Session) -> dict[str, int]:
    """นับรถที่ event ล่าสุดของป้ายแต่ละทะเบียนมาจากกล้องขาเข้า แยกตามประเภทรถ"""
    # latest event id ต่อ license_plate
    subq = (
        db.query(
            AnprEvent.license_plate.label("plate"),
            func.max(AnprEvent.id).label("max_id"),
        )
        .group_by(AnprEvent.license_plate)
        .subquery()
    )
    rows = (
        db.query(AnprEvent.camera_key)
        .join(subq, AnprEvent.id == subq.c.max_id)
        .all()
    )
    counts = {"car": 0, "motorcycle": 0}
    for (camera_key,) in rows:
        if CAMERA_DIRECTION.get(camera_key) != "in":
            continue
        v = CAMERA_VEHICLE_TYPE.get(camera_key, "car")
        counts[v] = counts.get(v, 0) + 1
    return counts


# --------------------------------------------------------------------
@router.get("/status")
def parking_status(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    car_cap = _get_int_setting(db, "car_capacity", DEFAULT_CAR_CAPACITY)
    mc_cap = _get_int_setting(db, "mc_capacity", DEFAULT_MC_CAPACITY)
    counts = _count_inside(db)
    return {
        "car": {
            "capacity": car_cap,
            "occupied": counts["car"],
            "available": max(0, car_cap - counts["car"]),
        },
        "motorcycle": {
            "capacity": mc_cap,
            "occupied": counts["motorcycle"],
            "available": max(0, mc_cap - counts["motorcycle"]),
        },
        "total": {
            "capacity": car_cap + mc_cap,
            "occupied": counts["car"] + counts["motorcycle"],
        },
    }


@router.get("/capacity")
def get_capacity(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {
        "car_capacity": _get_int_setting(db, "car_capacity", DEFAULT_CAR_CAPACITY),
        "mc_capacity": _get_int_setting(db, "mc_capacity", DEFAULT_MC_CAPACITY),
    }


@router.put("/capacity")
def set_capacity(
    payload: CapacityIn,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _set_setting(db, "car_capacity", str(payload.car_capacity))
    _set_setting(db, "mc_capacity", str(payload.mc_capacity))
    db.commit()
    return {"ok": True, **payload.model_dump()}


@router.get("/inside")
def list_inside(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """รายการรถที่ยังจอดในลาน (พร้อมเวลาเข้า)"""
    subq = (
        db.query(
            AnprEvent.license_plate.label("plate"),
            func.max(AnprEvent.id).label("max_id"),
        )
        .group_by(AnprEvent.license_plate)
        .subquery()
    )
    rows = (
        db.query(AnprEvent)
        .join(subq, AnprEvent.id == subq.c.max_id)
        .all()
    )
    inside = [ev for ev in rows if CAMERA_DIRECTION.get(ev.camera_key) == "in"]

    # batch lookup ระดับสมาชิก/เจ้าของ จาก plate_list (คันเดียว query) — ใช้กรองระดับ
    plates = [ev.license_plate for ev in inside]
    pl_map: dict[str, PlateList] = {}
    if plates:
        # selectinload(PlateList.member) กัน N+1: ไม่งั้น pl.member ในลูปข้างล่างจะยิง query
        # แยกทีละแถว (ช้ามากตอนรถในลานเยอะ เช่น 150+ คัน)
        for pl in (
            db.query(PlateList)
            .options(selectinload(PlateList.member))
            .filter(PlateList.license_plate.in_(plates))
            .all()
        ):
            pl_map[pl.license_plate] = pl

    now = datetime.now()
    result = []
    for ev in inside:
        pl = pl_map.get(ev.license_plate)
        member_level = (pl.member_type if pl else None) or "visitor"
        owner_name = None
        if pl:
            owner_name = pl.owner_name or (pl.member.full_name if pl.member else None)
        # ระยะเวลาที่จอด (นาที)
        try:
            duration_min = max(0, int((now - ev.event_time).total_seconds() // 60))
        except Exception:
            duration_min = 0
        result.append({
            "license_plate": ev.license_plate,
            "vehicle_type": CAMERA_VEHICLE_TYPE.get(ev.camera_key, "car"),
            "member_level": member_level,        # vip / member / visitor
            "owner_name": owner_name,
            "in_list": pl is not None,           # ลงทะเบียนในระบบไหม
            "camera_key": ev.camera_key,
            "camera_name": ev.camera_name,
            "entered_at": ev.event_time.isoformat(),
            "duration_min": duration_min,
            "status": "inside",                  # ยังจอดอยู่ (รถออกแล้วจะไม่อยู่ในลิสต์นี้)
            "snapshot_path": ev.snapshot_path,
        })
    result.sort(key=lambda r: r["entered_at"], reverse=True)
    return result
