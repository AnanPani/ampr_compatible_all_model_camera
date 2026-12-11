"""
ANPR Event History API
"""
import math
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import asc, desc
from sqlalchemy.orm import Session

from app.config import CAMERA_DIRECTION, CAMERA_VEHICLE_TYPE
from app.database import get_db
from app.models import AnprEvent, CameraConfig, PlateList, User
from app.schemas import AnprEventOut
from app.services.auth import get_current_user, require_admin

router = APIRouter(prefix="/api/events", tags=["events"])

# หน้าประวัติเข้า-ออกเปิดโดยไม่ระบุช่วงวันที่บ่อยที่สุด (ดูล่าสุด) — ถ้าไม่จำกัดช่วงเวลาเลย
# จะ query event ทั้งตาราง (ยิ่งใช้งานนานสะสมยิ่งช้า เช่น 150 สมาชิก จอด-ออกทุกวันหลายเดือน)
# ดีฟอลต์ย้อนหลัง 30 วันเมื่อไม่ได้ระบุ start/end/license_plate เลย — ถ้าค้นด้วยทะเบียนเจาะจง
# หรือระบุช่วงวันที่เองแล้ว ไม่จำกัดเพิ่ม (ผลลัพธ์แคบอยู่แล้วจาก filter อื่น)
DEFAULT_HISTORY_DAYS = 30


class EventPlateUpdate(BaseModel):
    license_plate: str = Field(min_length=1, max_length=32)


@router.get("", response_model=list[AnprEventOut])
def list_events(
    camera_key: str | None = Query(None),
    license_plate: str | None = Query(None),
    list_status: str | None = Query(None),
    start: datetime | None = Query(None),
    end: datetime | None = Query(None),
    limit: int = Query(50, le=500),
    offset: int = 0,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(AnprEvent)
    if camera_key:
        q = q.filter(AnprEvent.camera_key == camera_key)
    if license_plate:
        q = q.filter(AnprEvent.license_plate.like(f"%{license_plate}%"))
    if list_status:
        q = q.filter(AnprEvent.list_status == list_status)
    if start:
        q = q.filter(AnprEvent.event_time >= start)
    if end:
        q = q.filter(AnprEvent.event_time <= end)
    q = q.order_by(desc(AnprEvent.event_time)).offset(offset).limit(limit)
    return q.all()


@router.get("/sessions")
def list_sessions(
    license_plate: str | None = Query(None),
    member_type: str | None = Query(None, description="vip | member | visitor — กรองตามระดับสมาชิก"),
    start: datetime | None = Query(None),
    end: datetime | None = Query(None),
    limit: int = Query(200, le=1000),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """ประวัติการจอดแบบ "จับคู่เข้า-ออก" (1 แถว = 1 รอบจอด)
    - จับคู่ event ขาเข้ากับขาออกของทะเบียนเดียวกันตามลำดับเวลา
    - แนบรูปทั้งขาเข้าและขาออก + ระดับสมาชิก + ประเภทรถ + ระยะเวลา
    """
    if not start and not end and not license_plate:
        start = datetime.now() - timedelta(days=DEFAULT_HISTORY_DAYS)

    q = db.query(AnprEvent)
    if license_plate:
        q = q.filter(AnprEvent.license_plate.like(f"%{license_plate}%"))
    if start:
        q = q.filter(AnprEvent.event_time >= start)
    if end:
        q = q.filter(AnprEvent.event_time <= end)
    events = q.order_by(asc(AnprEvent.event_time)).all()

    # จับคู่ตามลำดับเวลา: เจอ "เข้า" เปิดรอบ, เจอ "ออก" ปิดรอบกับ "เข้า" ที่ค้างอยู่
    open_entry: dict[str, AnprEvent] = {}
    sessions: list[dict] = []

    def _push(entry: AnprEvent | None, exit_ev: AnprEvent | None):
        ref = entry or exit_ev
        if ref is None:
            return
        dur = None
        if entry and exit_ev:
            dur = max(0, math.ceil((exit_ev.event_time - entry.event_time).total_seconds() / 60))
        sessions.append({
            "license_plate": ref.license_plate,
            "entry_id": entry.id if entry else None,
            "exit_id": exit_ev.id if exit_ev else None,
            "vehicle_type": CAMERA_VEHICLE_TYPE.get(ref.camera_key, "car"),
            "list_status": ref.list_status,
            "entry_time": entry.event_time.isoformat() if entry else None,
            "entry_snapshot": entry.snapshot_path if entry else None,
            "entry_plate_img": entry.plate_image_path if entry else None,
            "exit_time": exit_ev.event_time.isoformat() if exit_ev else None,
            "exit_snapshot": exit_ev.snapshot_path if exit_ev else None,
            "exit_plate_img": exit_ev.plate_image_path if exit_ev else None,
            "duration_min": dur,
        })

    for ev in events:
        direction = CAMERA_DIRECTION.get(ev.camera_key)
        plate = ev.license_plate
        if direction == "in":
            # ถ้ามี "เข้า" ค้างอยู่แล้ว (ไม่มีออกคั่น) → ปิดอันเก่าเป็นรอบที่ยังไม่ออก
            if plate in open_entry:
                _push(open_entry.pop(plate), None)
            open_entry[plate] = ev
        elif direction == "out":
            _push(open_entry.pop(plate, None), ev)
        else:
            _push(ev, None)
    # เหลือ "เข้า" ที่ยังไม่ออก (ยังจอดอยู่)
    for entry in open_entry.values():
        _push(entry, None)

    # ระดับสมาชิกจาก plate_list (batch query)
    plates = list({s["license_plate"] for s in sessions})
    level_map: dict[str, str] = {}
    if plates:
        for pl in db.query(PlateList).filter(PlateList.license_plate.in_(plates)).all():
            level_map[pl.license_plate] = pl.member_type or "visitor"
    for s in sessions:
        s["member_level"] = level_map.get(s["license_plate"], "visitor")

    # กรองตามระดับสมาชิก (ถ้าระบุ)
    mt = (member_type or "").strip().lower()
    if mt in ("vip", "member", "visitor"):
        sessions = [s for s in sessions if s["member_level"] == mt]

    # เรียงล่าสุดก่อน (ตามเวลาออก ถ้าไม่มีใช้เวลาเข้า) + จำกัดจำนวน
    sessions.sort(key=lambda s: (s["exit_time"] or s["entry_time"] or ""), reverse=True)
    return sessions[:limit]


@router.patch("/{event_id}/plate", response_model=AnprEventOut)
def edit_event_plate(
    event_id: int,
    payload: EventPlateUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """แก้ป้ายทะเบียนของ event เอง (เคสกล้องอ่านผิด/อ่านไม่ออก) — ข้อ 8
    แก้แล้วประเมินสถานะ allow/block/unknown ใหม่จาก plate_list
    """
    ev = db.query(AnprEvent).filter(AnprEvent.id == event_id).first()
    if not ev:
        raise HTTPException(404, "ไม่พบ event")
    plate = payload.license_plate.strip().upper()
    ev.license_plate = plate
    # ประเมินสถานะใหม่
    pl = db.query(PlateList).filter(PlateList.license_plate == plate).first()
    if not pl:
        ev.list_status = "unknown"
    else:
        ev.list_status = "allowed" if pl.list_type == "allow" else "blocked"
    db.commit()
    db.refresh(ev)
    return ev


@router.get("/latest")
def latest_per_camera(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    keys = [r.key for r in db.query(CameraConfig).filter(
        CameraConfig.enabled == True  # noqa: E712
    ).all()]
    out: dict[str, AnprEventOut | None] = {}
    for key in keys:
        row = (
            db.query(AnprEvent)
            .filter(AnprEvent.camera_key == key)
            .order_by(desc(AnprEvent.event_time))
            .first()
        )
        out[key] = AnprEventOut.model_validate(row) if row else None
    return out
