"""
Dashboard summary stats — รวมตัวเลขที่หน้า Snap Monitor ใช้
"""
from __future__ import annotations

from datetime import datetime, time

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import CAMERA_DIRECTION, CAMERA_VEHICLE_TYPE
from app.database import get_db
from app.models import AnprEvent, PlateList, User
from app.services.auth import require_admin

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


def _start_of_today() -> datetime:
    return datetime.combine(datetime.now().date(), time.min)


@router.get("/stats")
def stats(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """ตัวเลข 4 การ์ดบน Snap Monitor + ข้อมูล chart"""
    start = _start_of_today()
    today = (
        db.query(AnprEvent)
        .filter(AnprEvent.event_time >= start)
        .all()
    )

    entries_today = 0
    exits_today = 0
    by_type = {"car": 0, "motorcycle": 0}
    hourly = {h: {"in": 0, "out": 0} for h in range(24)}

    for ev in today:
        direction = CAMERA_DIRECTION.get(ev.camera_key)
        vtype = CAMERA_VEHICLE_TYPE.get(ev.camera_key, "car")
        hour = ev.event_time.hour
        if direction == "in":
            entries_today += 1
            by_type[vtype] = by_type.get(vtype, 0) + 1
            hourly[hour]["in"] += 1
        elif direction == "out":
            exits_today += 1
            hourly[hour]["out"] += 1

    members_count = db.query(func.count(PlateList.id)).filter(
        PlateList.list_type == "allow"
    ).scalar() or 0
    blacklist_count = db.query(func.count(PlateList.id)).filter(
        PlateList.list_type == "block"
    ).scalar() or 0

    return {
        "entries_today": entries_today,
        "exits_today": exits_today,
        "members_count": members_count,
        "blacklist_count": blacklist_count,
        "by_type": by_type,
        "hourly": [
            {"hour": h, "in": hourly[h]["in"], "out": hourly[h]["out"]}
            for h in range(24)
        ],
    }
