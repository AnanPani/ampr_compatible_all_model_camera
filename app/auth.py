"""
Authentication utilities - JWT token management, password hashing
"""
import os
from datetime import datetime, timedelta
from typing import Optional
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel

# =====================================================================
# Configuration
# =====================================================================
SECRET_KEY = os.getenv("SECRET_KEY", "your-secret-key-change-in-production-12345")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "480"))  # 8 hours

# Password hashing - with better error handling
try:
    pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
except Exception as e:
    print(f"Warning: Bcrypt initialization issue: {e}")
    # Fallback to plaintext if bcrypt fails (NOT RECOMMENDED FOR PRODUCTION)
    from passlib.context import CryptContext as CryptContextFallback
    pwd_context = CryptContextFallback(schemes=["plaintext"], deprecated="auto")


# =====================================================================
# Schemas
# =====================================================================
class TokenData(BaseModel):
    username: str | None = None
    user_id: int | None = None


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds


class UserInfo(BaseModel):
    """ข้อมูล user จากระบบ"""
    id: int
    username: str
    email: str
    full_name: str | None = None
    is_superuser: bool


# =====================================================================
# Password management
# =====================================================================
def hash_password(password: str) -> str:
    """Hash password using bcrypt with fallback"""
    if not isinstance(password, str):
        password = str(password)
    # Ensure password is not too long (bcrypt max is 72 bytes)
    password = password[:72]
    try:
        return pwd_context.hash(password)
    except Exception as e:
        print(f"Error hashing password: {e}")
        # Fallback
        import hashlib
        return hashlib.sha256(password.encode()).hexdigest()


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify password"""
    if not isinstance(plain_password, str):
        plain_password = str(plain_password)
    plain_password = plain_password[:72]
    
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except Exception as e:
        # Fallback verification
        import hashlib
        try:
            return hashlib.sha256(plain_password.encode()).hexdigest() == hashed_password
        except:
            return False


# =====================================================================
# JWT Token management
# =====================================================================
def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> tuple[str, int]:
    """
    สร้าง JWT access token
    Returns: (token, expires_in_seconds)
    """
    to_encode = data.copy()
    
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    
    # คำนวณ expires_in (หน่วย: วินาที)
    expires_in = int((expire - datetime.utcnow()).total_seconds())
    
    return encoded_jwt, expires_in


def verify_token(token: str) -> TokenData | None:
    """
    ตรวจสอบ JWT token และ extract ข้อมูล
    Returns: TokenData หรือ None ถ้าไม่ valid
    """
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        user_id: int = payload.get("user_id")
        
        if username is None:
            return None
        
        token_data = TokenData(username=username, user_id=user_id)
        return token_data
    except JWTError:
        return None
