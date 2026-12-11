"""
Admin Router - CRUD for plates, users, events, statistics
"""
import logging
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from sqlalchemy import func, and_, or_

from app.auth import hash_password, verify_password
from app.database import get_db
from app.models import AdminUser, PlateList, AnprEvent
from app.routers.auth import get_current_user
from app.schemas import (
    AdminUserCreate, AdminUserUpdate, AdminUserChangePassword,
    UserInfoResponse, PlateListIn, PlateListOut, DashboardStats,
    EventFilterRequest, PlateUpdateRequest
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["admin"])


# =====================================================================
# Dependencies
# =====================================================================

def get_current_admin(current_user: AdminUser = Depends(get_current_user)) -> AdminUser:
    """ตรวจสอบว่า user เป็น admin (superuser)"""
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required"
        )
    return current_user


# =====================================================================
# Dashboard & Statistics
# =====================================================================

@router.get("/dashboard/stats", response_model=DashboardStats)
def get_dashboard_stats(
    current_user: AdminUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    ดึง dashboard statistics
    
    Includes:
    - จำนวน event ทั้งหมด
    - allowed / blocked / unknown events
    - จำนวน users และ plates
    """
    total_events = db.query(func.count(AnprEvent.id)).scalar() or 0
    total_allowed = db.query(func.count(AnprEvent.id)).filter(
        AnprEvent.list_status == "allowed"
    ).scalar() or 0
    total_blocked = db.query(func.count(AnprEvent.id)).filter(
        AnprEvent.list_status == "blocked"
    ).scalar() or 0
    unknown_count = db.query(func.count(AnprEvent.id)).filter(
        AnprEvent.list_status == "unknown"
    ).scalar() or 0
    
    total_users = db.query(func.count(AdminUser.id)).scalar() or 0
    total_plates = db.query(func.count(PlateList.id)).scalar() or 0
    allowed_plates = db.query(func.count(PlateList.id)).filter(
        PlateList.list_type == "allow"
    ).scalar() or 0
    blocked_plates = db.query(func.count(PlateList.id)).filter(
        PlateList.list_type == "block"
    ).scalar() or 0
    
    return DashboardStats(
        total_events=total_events,
        total_allowed=total_allowed,
        total_blocked=total_blocked,
        unknown_count=unknown_count,
        total_users=total_users,
        total_plates=total_plates,
        allowed_plates=allowed_plates,
        blocked_plates=blocked_plates
    )


# =====================================================================
# User Management
# =====================================================================

@router.get("/users", response_model=list[UserInfoResponse])
def list_users(
    current_user: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    รายชื่อ admin users ทั้งหมด (admin only)
    """
    users = db.query(AdminUser).order_by(AdminUser.created_at.desc()).all()
    return [UserInfoResponse.from_orm(u) for u in users]


@router.post("/users", response_model=UserInfoResponse)
def create_admin_user(
    payload: AdminUserCreate,
    current_user: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    สร้าง admin user ใหม่ (admin only)
    """
    # ตรวจสอบ username ซ้ำ
    existing_user = db.query(AdminUser).filter(
        or_(
            AdminUser.username == payload.username,
            AdminUser.email == payload.email
        )
    ).first()
    
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already exists"
        )
    
    new_user = AdminUser(
        username=payload.username,
        email=payload.email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name,
        is_superuser=payload.is_superuser
    )
    
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    logger.info(f"New admin user created: {new_user.username} by {current_user.username}")
    
    return UserInfoResponse.from_orm(new_user)


@router.get("/users/{user_id}", response_model=UserInfoResponse)
def get_user(
    user_id: int,
    current_user: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    ดึงข้อมูล user (admin only)
    """
    user = db.query(AdminUser).filter(AdminUser.id == user_id).first()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    return UserInfoResponse.from_orm(user)


@router.put("/users/{user_id}", response_model=UserInfoResponse)
def update_user(
    user_id: int,
    payload: AdminUserUpdate,
    current_user: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    แก้ไข user (admin only)
    """
    user = db.query(AdminUser).filter(AdminUser.id == user_id).first()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # ตรวจสอบ email ไม่ซ้ำ (ถ้า update email)
    if payload.email and payload.email != user.email:
        existing = db.query(AdminUser).filter(
            AdminUser.email == payload.email
        ).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email already exists"
            )
    
    update_data = payload.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(user, key, value)
    
    user.last_modified = datetime.utcnow()
    db.commit()
    db.refresh(user)
    
    logger.info(f"User {user.username} updated by {current_user.username}")
    
    return UserInfoResponse.from_orm(user)


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    current_user: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    ลบ user (admin only)
    """
    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete your own account"
        )
    
    user = db.query(AdminUser).filter(AdminUser.id == user_id).first()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    db.delete(user)
    db.commit()
    
    logger.info(f"User {user.username} deleted by {current_user.username}")
    
    return {"ok": True, "message": f"User {user.username} deleted"}


@router.post("/users/{user_id}/change-password")
def change_user_password(
    user_id: int,
    payload: AdminUserChangePassword,
    current_user: AdminUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    เปลี่ยน password ของ user
    - User สามารถเปลี่ยนของตัวเองได้เสมอ
    - Admin สามารถเปลี่ยนของคนอื่นได้โดยไม่ต้อง old password
    """
    user = db.query(AdminUser).filter(AdminUser.id == user_id).first()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # ตรวจสอบสิทธิ์
    if user_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot change other user's password"
        )
    
    # ถ้า user ที่เปลี่ยน password เป็นตัวเอง ต้องตรวจสอบ old password
    if user_id == current_user.id:
        if not verify_password(payload.old_password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid old password"
            )
    
    user.hashed_password = hash_password(payload.new_password)
    user.last_modified = datetime.utcnow()
    db.commit()
    
    logger.info(f"Password changed for user {user.username}")
    
    return {"ok": True, "message": "Password changed successfully"}


# =====================================================================
# Plates Management (CRUD)
# =====================================================================

@router.get("/plates", response_model=list[PlateListOut])
def list_plates_admin(
    list_type: str | None = Query(None, description="Filter by 'allow' or 'block'"),
    plate: str | None = Query(None, description="Search plate by partial match"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    current_user: AdminUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    รายชื่อป้ายทะเบียน (allow/block list) พร้อมการ filter
    
    **Query Parameters:**
    - list_type: "allow" หรือ "block"
    - plate: ค้นหาตามป้ายทะเบียน (partial match)
    - limit: จำนวนผลลัพธ์ (default: 100)
    - offset: pagination offset (default: 0)
    """
    q = db.query(PlateList)
    
    if list_type:
        q = q.filter(PlateList.list_type == list_type)
    
    if plate:
        q = q.filter(PlateList.license_plate.ilike(f"%{plate}%"))
    
    plates = q.order_by(PlateList.created_at.desc()).offset(offset).limit(limit).all()
    
    return [PlateListOut.from_orm(p) for p in plates]


@router.get("/plates/{plate_id}", response_model=PlateListOut)
def get_plate(
    plate_id: int,
    current_user: AdminUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    ดึงข้อมูลป้ายทะเบียนเฉพาะรายการ
    """
    plate = db.query(PlateList).filter(PlateList.id == plate_id).first()
    
    if not plate:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Plate not found"
        )
    
    return PlateListOut.from_orm(plate)


@router.post("/plates", response_model=PlateListOut)
def create_plate_admin(
    payload: PlateListIn,
    current_user: AdminUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    สร้าง/เพิ่มป้ายทะเบียนใหม่ลงใน allow/block list
    """
    existing = db.query(PlateList).filter(
        PlateList.license_plate == payload.license_plate
    ).first()
    
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="License plate already exists"
        )
    
    new_plate = PlateList(**payload.model_dump())
    db.add(new_plate)
    db.commit()
    db.refresh(new_plate)
    
    logger.info(f"New plate added: {new_plate.license_plate} ({new_plate.list_type}) by {current_user.username}")
    
    return PlateListOut.from_orm(new_plate)


@router.put("/plates/{plate_id}", response_model=PlateListOut)
def update_plate_admin(
    plate_id: int,
    payload: PlateUpdateRequest,
    current_user: AdminUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    แก้ไขข้อมูลป้ายทะเบียน
    """
    plate = db.query(PlateList).filter(PlateList.id == plate_id).first()
    
    if not plate:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Plate not found"
        )
    
    # ตรวจสอบ license_plate ไม่ซ้ำ (ถ้า update)
    if payload.license_plate and payload.license_plate != plate.license_plate:
        existing = db.query(PlateList).filter(
            PlateList.license_plate == payload.license_plate
        ).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="License plate already exists"
            )
    
    update_data = payload.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(plate, key, value)
    
    db.commit()
    db.refresh(plate)
    
    logger.info(f"Plate {plate.license_plate} updated by {current_user.username}")
    
    return PlateListOut.from_orm(plate)


@router.delete("/plates/{plate_id}")
def delete_plate_admin(
    plate_id: int,
    current_user: AdminUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    ลบป้ายทะเบียนออกจาก allow/block list
    """
    plate = db.query(PlateList).filter(PlateList.id == plate_id).first()
    
    if not plate:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Plate not found"
        )
    
    plate_number = plate.license_plate
    db.delete(plate)
    db.commit()
    
    logger.info(f"Plate {plate_number} deleted by {current_user.username}")
    
    return {"ok": True, "message": f"Plate {plate_number} deleted"}


@router.post("/plates/import")
def import_plates_bulk(
    plates: list[PlateListIn],
    current_user: AdminUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Import หลายป้ายทะเบียนในครั้งเดียว
    
    **Body:**
    ```json
    [
      {
        "license_plate": "ก-123456",
        "list_type": "allow",
        "owner_name": "John Doe"
      },
      ...
    ]
    ```
    """
    added = 0
    skipped = 0
    errors = []
    
    for payload in plates:
        try:
            existing = db.query(PlateList).filter(
                PlateList.license_plate == payload.license_plate
            ).first()
            
            if existing:
                skipped += 1
                continue
            
            new_plate = PlateList(**payload.model_dump())
            db.add(new_plate)
            added += 1
        except Exception as e:
            errors.append(f"Error adding {payload.license_plate}: {str(e)}")
    
    db.commit()
    
    logger.info(f"Bulk import: {added} added, {skipped} skipped by {current_user.username}")
    
    return {
        "added": added,
        "skipped": skipped,
        "errors": errors,
        "message": f"Imported {added} plates, skipped {skipped} duplicates"
    }


# =====================================================================
# Events Management
# =====================================================================

@router.get("/events", response_model=list[dict])
def list_events_admin(
    camera_key: str | None = None,
    plate: str | None = None,
    status: str | None = Query(None, description="Filter by 'allowed', 'blocked', or 'unknown'"),
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    current_user: AdminUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    รายชื่อ ANPR events พร้อมการ filter
    """
    q = db.query(AnprEvent)
    
    if camera_key:
        q = q.filter(AnprEvent.camera_key == camera_key)
    
    if plate:
        q = q.filter(AnprEvent.license_plate.ilike(f"%{plate}%"))
    
    if status:
        q = q.filter(AnprEvent.list_status == status)
    
    if from_date:
        q = q.filter(AnprEvent.event_time >= from_date)
    
    if to_date:
        q = q.filter(AnprEvent.event_time <= to_date)
    
    events = q.order_by(AnprEvent.event_time.desc()).offset(offset).limit(limit).all()
    
    result = []
    for event in events:
        result.append({
            "id": event.id,
            "camera_key": event.camera_key,
            "camera_name": event.camera_name,
            "license_plate": event.license_plate,
            "plate_color": event.plate_color,
            "confidence": event.confidence,
            "event_time": event.event_time.isoformat(),
            "list_status": event.list_status,
            "gate_opened": event.gate_opened,
            "snapshot_path": event.snapshot_path
        })
    
    return result


@router.delete("/events/{event_id}")
def delete_event(
    event_id: int,
    current_user: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    ลบ event (admin only)
    """
    event = db.query(AnprEvent).filter(AnprEvent.id == event_id).first()
    
    if not event:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event not found"
        )
    
    db.delete(event)
    db.commit()
    
    return {"ok": True, "message": "Event deleted"}


@router.delete("/events")
def delete_events_bulk(
    before_date: datetime,
    current_user: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    ลบ events เก่าก่อนวันที่ที่กำหนด (admin only)
    """
    count = db.query(AnprEvent).filter(
        AnprEvent.event_time < before_date
    ).delete()
    
    db.commit()
    
    logger.info(f"Bulk deleted {count} old events by {current_user.username}")
    
    return {"ok": True, "deleted_count": count, "message": f"Deleted {count} events"}
