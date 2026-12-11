"""
Authentication service
======================
- bcrypt: hash password ที่เก็บใน DB
- PyJWT: ออก token + decode token

JWT token รูปแบบ:
  - payload: {"sub": username, "role": "admin", "exp": ...}
  - expire ใน 24 ชั่วโมง
  - ส่งกลับ frontend เก็บใน localStorage
  - frontend แนบ header: Authorization: Bearer <token>
"""
from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User

# ====================================================================
# JWT settings
# ====================================================================
# ใน production ต้องเซตผ่าน env var เสมอ — ห้ามใช้ค่า default
JWT_SECRET = os.getenv("JWT_SECRET") or secrets.token_urlsafe(32)
JWT_ALG = "HS256"
JWT_EXPIRE_HOURS = 24

# bearer token สำหรับ FastAPI Swagger UI
bearer_scheme = HTTPBearer(auto_error=False)


# ====================================================================
# Password hashing
# ====================================================================
def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


# ====================================================================
# JWT
# ====================================================================
def create_token(username: str, role: str, shift: str = "day") -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": username,
        "role": role,
        "shift": shift,
        "iat": now,
        "exp": now + timedelta(hours=JWT_EXPIRE_HOURS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Token expired — please login again")
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Invalid token")


# ====================================================================
# FastAPI dependencies
# ====================================================================
def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """ดึง User ปัจจุบันจาก JWT token ทำงานทั้งกรณี
       - Authorization: Bearer <token>  (สำหรับ API calls)
       - ?token=...                     (สำหรับเปิดหน้าเว็บที่ต้องป้องกัน)
    """
    token: str | None = None
    if credentials and credentials.credentials:
        token = credentials.credentials
    else:
        # fallback: ดูจาก query string
        token = request.query_params.get("token")
        if not token:
            # หรือดูจาก cookie
            token = request.cookies.get("token")

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_token(token)
    username = payload.get("sub")
    if not username:
        raise HTTPException(401, "Invalid token payload")

    user = db.query(User).filter(User.username == username).first()
    if not user or not user.is_active:
        raise HTTPException(401, "User not found or disabled")
    # กะของ session นี้ (มาจาก token ที่เลือกตอน login) — ไม่ใช่ column ใน DB
    user.active_shift = payload.get("shift") or getattr(user, "shift", "day") or "day"
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    """ต้องเป็น admin เท่านั้น (สำหรับ endpoint ที่แก้ค่าระบบ)"""
    if user.role != "admin":
        raise HTTPException(403, "Admin permission required")
    return user
