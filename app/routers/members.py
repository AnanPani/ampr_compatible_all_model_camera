"""
Member (สมาชิก/ผู้พักอาศัย) CRUD + photo upload
=================================================
1 สมาชิก ↔ หลายทะเบียนรถ (PlateList) ผ่าน FK plate_list.member_id

หน้า admin เพิ่มสมาชิก:
  - กรอกข้อมูลส่วนตัว (ห้อง, ที่อยู่, บัตร ปชช., email, เบอร์)
  - อัปโหลดรูปเจ้าของ
  - เพิ่มทะเบียนรถได้หลายคัน
"""
from __future__ import annotations

import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session, selectinload

from app.config import SNAPSHOT_DIR
from app.database import get_db
from app.models import Member, PlateList, User
from app.schemas import MemberCreate, MemberIn, MemberOut, MemberPlateIn
from app.services.auth import require_admin

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/members", tags=["members"])

# ----- photo storage -----
PHOTO_DIR = Path(SNAPSHOT_DIR).parent / "member_photos"
PHOTO_DIR.mkdir(parents=True, exist_ok=True)


def _next_member_code(db: Session) -> str:
    """ออกรหัสสมาชิกถัดไป (MEM0001, MEM0002, ...)"""
    last = db.query(Member).order_by(Member.id.desc()).first()
    n = (last.id + 1) if last else 1
    return f"MEM{n:04d}"


def _upsert_plates(db: Session, member: Member, plate_payloads: list[MemberPlateIn]):
    """แทนที่ทะเบียนของสมาชิกตาม payload ใหม่
    - ทะเบียนที่หายไป → unlink (set member_id = None, ไม่ลบ — กันลบ history)
    - ทะเบียนใหม่ → สร้าง / link
    """
    existing = {p.license_plate: p for p in (member.plates or [])}
    keep_plates = set()

    for pp in plate_payloads:
        plate_text = pp.license_plate.strip()
        keep_plates.add(plate_text)

        # ค้นหา plate ในระบบทั้งหมด (อาจมีอยู่แล้วแต่ไม่ผูกใคร)
        row = db.query(PlateList).filter(PlateList.license_plate == plate_text).first()
        if row:
            # อัปเดต — sync field สมาชิกลงในทะเบียน
            row.member_id = member.id
            row.list_type = member.list_type
            row.member_type = member.member_type
            row.owner_name = member.full_name
            row.phone = member.phone
            row.valid_from = member.valid_from
            row.valid_to = member.valid_to
            row.province = pp.province
            row.vehicle_type = pp.vehicle_type
            row.vehicle_brand = pp.vehicle_brand
            row.vehicle_color = pp.vehicle_color
            if pp.note:
                row.note = pp.note
        else:
            db.add(PlateList(
                license_plate=plate_text,
                list_type=member.list_type,
                member_type=member.member_type,
                owner_name=member.full_name,
                phone=member.phone,
                valid_from=member.valid_from,
                valid_to=member.valid_to,
                member_id=member.id,
                province=pp.province,
                vehicle_type=pp.vehicle_type,
                vehicle_brand=pp.vehicle_brand,
                vehicle_color=pp.vehicle_color,
                note=pp.note,
            ))

    # ทะเบียนเดิมที่ไม่ได้ส่งมา → ปลด link
    for plate_text, row in existing.items():
        if plate_text not in keep_plates:
            row.member_id = None


# ============================================================
@router.get("", response_model=list[MemberOut])
def list_members(
    search: str | None = Query(None),
    list_type: str | None = Query(None),
    member_type: str | None = Query(None),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    q = db.query(Member).options(selectinload(Member.plates))
    if search:
        like = f"%{search.strip()}%"
        # ค้นด้วยข้อมูลสมาชิก หรือ "ป้ายทะเบียนของสมาชิก" ก็ได้ (subquery หา member_id ที่มี
        # ทะเบียนตรง keyword) — ตอบโจทย์ลูกค้าที่อยากค้นจากทะเบียนโดยตรง ไม่ต้องรู้ชื่อสมาชิก
        plate_member_ids = db.query(PlateList.member_id).filter(
            PlateList.license_plate.ilike(like),
            PlateList.member_id.isnot(None),
        )
        q = q.filter(
            (Member.full_name.ilike(like))
            | (Member.code.ilike(like))
            | (Member.room.ilike(like))
            | (Member.phone.ilike(like))
            | (Member.id_card.ilike(like))
            | (Member.id.in_(plate_member_ids))
        )
    if list_type:
        q = q.filter(Member.list_type == list_type)
    if member_type:
        q = q.filter(Member.member_type == member_type)
    return q.order_by(Member.id.desc()).all()


@router.get("/{member_id}", response_model=MemberOut)
def get_member(
    member_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    m = db.query(Member).options(selectinload(Member.plates)).filter(
        Member.id == member_id
    ).first()
    if not m:
        raise HTTPException(404, "ไม่พบสมาชิก")
    return m


@router.post("", response_model=MemberOut, status_code=201)
def create_member(
    payload: MemberCreate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    # validate ทะเบียนซ้ำกับสมาชิกอื่น
    plate_texts = [p.license_plate.strip() for p in payload.plates]
    if len(set(plate_texts)) != len(plate_texts):
        raise HTTPException(400, "มีทะเบียนซ้ำกันใน form")
    for pt in plate_texts:
        existing = db.query(PlateList).filter(
            PlateList.license_plate == pt,
            PlateList.member_id.isnot(None),
        ).first()
        if existing:
            raise HTTPException(400, f"ทะเบียน {pt} ผูกกับสมาชิกอื่นอยู่แล้ว")

    data = payload.model_dump(exclude={"plates"})
    m = Member(**data, code=_next_member_code(db))
    db.add(m)
    db.flush()  # ได้ id ก่อน
    _upsert_plates(db, m, payload.plates)
    db.commit()
    db.refresh(m)
    logger.info("Created member %s (id=%d) with %d plate(s)",
                m.code, m.id, len(payload.plates))
    # auto-sync trust list ในกล้อง (พื้นหลัง ไม่บล็อก response) — VIP/Member ที่เพิ่งเพิ่ม
    # จะเปิดไม้กั้นได้ทันทีจากในกล้อง ไม่ต้องรอรอบ 15 นาที และไม่ต้องกดปุ่ม Sync เอง
    from app.services.camera_vendor import trigger_trust_list_sync_async as trigger_sync_async
    trigger_sync_async()
    return db.query(Member).options(selectinload(Member.plates)).get(m.id)


@router.put("/{member_id}", response_model=MemberOut)
def update_member(
    member_id: int,
    payload: MemberCreate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    m = db.query(Member).options(selectinload(Member.plates)).filter(
        Member.id == member_id
    ).first()
    if not m:
        raise HTTPException(404, "ไม่พบสมาชิก")

    # validate ทะเบียนซ้ำกับสมาชิกอื่น
    plate_texts = [p.license_plate.strip() for p in payload.plates]
    if len(set(plate_texts)) != len(plate_texts):
        raise HTTPException(400, "มีทะเบียนซ้ำกันใน form")
    for pt in plate_texts:
        conflict = db.query(PlateList).filter(
            PlateList.license_plate == pt,
            PlateList.member_id.isnot(None),
            PlateList.member_id != member_id,
        ).first()
        if conflict:
            raise HTTPException(400, f"ทะเบียน {pt} ผูกกับสมาชิกอื่นอยู่แล้ว")

    for k, v in payload.model_dump(exclude={"plates"}).items():
        setattr(m, k, v)
    _upsert_plates(db, m, payload.plates)
    db.commit()
    db.refresh(m)
    # auto-sync trust list ในกล้อง (พื้นหลัง) — เผื่อแก้ประเภทสมาชิก/สถานะระงับ/เพิ่ม-ลบทะเบียน
    from app.services.camera_vendor import trigger_trust_list_sync_async as trigger_sync_async
    trigger_sync_async()
    return db.query(Member).options(selectinload(Member.plates)).get(m.id)


@router.delete("/{member_id}", status_code=204)
def delete_member(
    member_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    m = db.query(Member).filter(Member.id == member_id).first()
    if not m:
        raise HTTPException(404, "ไม่พบสมาชิก")
    # ปลด link ทะเบียน (ไม่ลบ plates — เก็บเป็น history)
    db.query(PlateList).filter(PlateList.member_id == member_id).update(
        {PlateList.member_id: None}
    )
    # ลบรูป
    if m.photo_path:
        try:
            (PHOTO_DIR.parent / m.photo_path.lstrip("/static/")).unlink(missing_ok=True)
        except Exception:
            pass
    db.delete(m)
    db.commit()
    # auto-sync trust list ในกล้อง (พื้นหลัง) — ทะเบียนของสมาชิกที่ลบต้องถูกถอดออกจากกล้อง
    from app.services.camera_vendor import trigger_trust_list_sync_async as trigger_sync_async
    trigger_sync_async()


# ============================================================
# Photo upload
# ============================================================
@router.post("/{member_id}/photo")
async def upload_photo(
    member_id: int,
    file: UploadFile = File(...),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    m = db.query(Member).filter(Member.id == member_id).first()
    if not m:
        raise HTTPException(404, "ไม่พบสมาชิก")
    if file.content_type and not file.content_type.startswith("image/"):
        raise HTTPException(400, "ต้องเป็นไฟล์รูปภาพเท่านั้น")

    ext = (Path(file.filename or "").suffix or ".jpg").lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    fname = f"member_{member_id}_{uuid.uuid4().hex[:8]}{ext}"
    fpath = PHOTO_DIR / fname
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(400, "ไฟล์ใหญ่เกิน 5MB")
    fpath.write_bytes(content)

    # ลบรูปเก่า
    if m.photo_path:
        try:
            old = Path(__file__).resolve().parents[1] / m.photo_path.lstrip("/")
            old.unlink(missing_ok=True)
        except Exception:
            pass

    m.photo_path = f"/static/member_photos/{fname}"
    db.commit()
    return {"ok": True, "photo_path": m.photo_path}
