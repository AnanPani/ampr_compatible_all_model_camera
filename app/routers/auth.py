"""
Auth routes
"""
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.schemas import (
    LoginIn, LoginOut, ChangePasswordIn, UserOut, UserCreate, UserUpdate,
)
from app.services.auth import (
    create_token, hash_password, verify_password,
    get_current_user, require_admin,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=LoginOut)
def login(payload: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == payload.username).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง")
    if not user.is_active:
        raise HTTPException(403, "บัญชีนี้ถูกปิดใช้งาน")
    # กะของ session นี้: ใช้ค่าที่เลือกตอน login ถ้าไม่ส่งมาใช้กะเริ่มต้นของ user
    shift = payload.shift if payload.shift in ("day", "night") else (user.shift or "day")
    token = create_token(user.username, user.role, shift)
    user.last_login = datetime.utcnow()
    db.commit()
    return LoginOut(
        access_token=token,
        username=user.username,
        role=user.role,
        full_name=user.full_name,
        shift=shift,
    )


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.post("/change-password")
def change_password(
    payload: ChangePasswordIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(payload.old_password, user.password_hash):
        raise HTTPException(400, "รหัสผ่านเดิมไม่ถูกต้อง")
    user.password_hash = hash_password(payload.new_password)
    db.commit()
    return {"ok": True}


# ====================================================================
# User management (CRUD) — admin only
# ====================================================================
@router.get("/users", response_model=list[UserOut])
def list_users(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return db.query(User).order_by(User.created_at.desc()).all()


@router.post("/users", response_model=UserOut)
def create_user(
    payload: UserCreate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if db.query(User).filter(User.username == payload.username).first():
        raise HTTPException(400, "มีชื่อผู้ใช้นี้อยู่แล้ว")
    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        role=payload.role,
        shift=payload.shift,
        is_active=payload.is_active,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.put("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    payload: UserUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(404, "ไม่พบผู้ใช้")
    data = payload.model_dump(exclude_unset=True)
    if "password" in data:
        pw = data.pop("password")
        if pw:
            user.password_hash = hash_password(pw)
    for key, value in data.items():
        setattr(user, key, value)
    db.commit()
    db.refresh(user)
    return user


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    me: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if user_id == me.id:
        raise HTTPException(400, "ลบบัญชีตัวเองไม่ได้")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(404, "ไม่พบผู้ใช้")
    db.delete(user)
    db.commit()
    return {"ok": True}
