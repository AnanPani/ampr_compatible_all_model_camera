"""
Pydantic schemas
"""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field, field_validator


# ====================================================================
# Auth
# ====================================================================
class LoginIn(BaseModel):
    username: str
    password: str
    shift: str | None = None  # day / night — เลือกตอน login (default = กะของ user)


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    role: str
    full_name: str | None = None
    shift: str = "day"


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6)


class UserOut(BaseModel):
    id: int
    username: str
    full_name: str | None = None
    role: str
    shift: str = "day"
    is_active: bool
    created_at: datetime
    last_login: datetime | None = None
    active_shift: str | None = None  # กะของ session ปัจจุบัน (เฉพาะ /me)

    class Config:
        from_attributes = True


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=4)
    full_name: str | None = None
    role: Literal["admin", "user"] = "user"
    shift: Literal["day", "night"] = "day"
    is_active: bool = True


class UserUpdate(BaseModel):
    full_name: str | None = None
    role: Literal["admin", "user"] | None = None
    shift: Literal["day", "night"] | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=4)


# ====================================================================
# Camera config
# ====================================================================
class CameraConfigIn(BaseModel):
    name: str
    ip: str
    port: int = 80
    username: str = "admin"
    password: str
    # ป้ายชื่อรุ่น (แสดงผลเท่านั้น) — ว่าง = ระบบเติมรุ่นตามยี่ห้อที่เลือกใน Settings ให้เอง
    model: str = ""
    rtsp_url: str | None = None
    channel: int = 1
    barrier_gate_num: int = Field(default=1, ge=1, le=2)
    enabled: bool = True
    auto_open_allowed: bool = True
    detection_mode: Literal["pull", "push"] = "push"


class CameraConfigOut(CameraConfigIn):
    id: int
    key: str
    updated_at: datetime

    class Config:
        from_attributes = True


class CameraStatus(BaseModel):
    key: str
    name: str
    ip: str
    model: str
    online: bool
    enabled: bool = True
    detection_mode: str = "push"
    last_error: str | None = None


# ====================================================================
# Events
# ====================================================================
class AnprEventOut(BaseModel):
    id: int
    camera_key: str
    camera_name: str
    license_plate: str
    plate_color: str | None = None
    direction: str | None = None
    confidence: int | None = None
    lane: int | None = None
    country: str | None = None
    vehicle_type: str | None = None
    vehicle_color: str | None = None
    event_time: datetime
    snapshot_path: str | None = None
    plate_image_path: str | None = None
    list_status: str
    gate_opened: bool

    class Config:
        from_attributes = True


# ====================================================================
# Barrier control
# ====================================================================
class BarrierControl(BaseModel):
    camera_key: str
    operation: Literal["on", "off", "stop", "locked"]
    barrier_gate_num: int = Field(default=1, ge=1, le=2)


# ====================================================================
# Card tap (ZKTeco CR20E) — แตะบัตร -> สั่งกล้อง mc ถ่าย+อ่านป้าย
# ====================================================================
class CardTapIn(BaseModel):
    card_no: str = Field(min_length=1, max_length=64)
    camera_key: str = "mc_entry"


# Keycard มอเตอร์ไซค์ (booth) — เครื่องอ่านตัวเดียวใช้ทั้งเข้า-ออก ต้องเลือกทิศเอง
class McKeycardIn(BaseModel):
    card_no: str = Field(min_length=1, max_length=64)
    direction: Literal["in", "out"]
    license_plate: str | None = None
    contact: str | None = None
    camera_key: str | None = None   # ไม่ระบุ -> เลือกจากทิศ (in->mc_entry, out->mc_exit)


# กรอกทะเบียน Manual (กล่องเขียว=เข้า / แดง=ออก) — เผื่อกล้องอ่านไม่ได้
class ManualEntryIn(BaseModel):
    license_plate: str = Field(min_length=1, max_length=32)
    direction: Literal["in", "out"]
    open_gate: bool = True          # True = บันทึก+เปิดไม้กั้น, False = บันทึกอย่างเดียว
    camera_key: str | None = None


# ====================================================================
# Plate list (whitelist/blacklist)
# ====================================================================
class PlateListIn(BaseModel):
    license_plate: str = Field(min_length=1, max_length=32)
    list_type: Literal["allow", "block"]
    member_type: Literal["vip", "member", "visitor"] = "member"
    owner_name: str | None = None
    phone: str | None = None
    note: str | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    member_id: int | None = None
    province: str | None = None
    vehicle_type: Literal["car", "motorcycle"] | None = None
    vehicle_brand: str | None = None
    vehicle_color: str | None = None


class PlateListOut(PlateListIn):
    id: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ====================================================================
# Member (สมาชิก/ผู้พักอาศัย — 1 คน มีหลายทะเบียน)
# ====================================================================
class MemberIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=128)
    room: str | None = None
    address: str | None = None
    id_card: str | None = None
    card_no: str | None = None   # เลขบัตร RFID (ZKTeco CR20E) — ใช้แตะบัตร trigger กล้อง mc
    email: str | None = None
    phone: str | None = None
    member_type: Literal["vip", "member", "visitor"] = "member"
    list_type: Literal["allow", "block"] = "allow"
    is_active: bool = True
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    note: str | None = None


class MemberPlateIn(BaseModel):
    """ทะเบียนใน form สมาชิก (ไม่ต้องระบุ list_type/member_type — ดึงจาก Member)"""
    license_plate: str = Field(min_length=1, max_length=32)
    province: str | None = None
    vehicle_type: Literal["car", "motorcycle"] | None = None
    vehicle_brand: str | None = None
    vehicle_color: str | None = None
    note: str | None = None


class MemberCreate(MemberIn):
    plates: list[MemberPlateIn] = Field(default_factory=list)


class MemberPlateOut(MemberPlateIn):
    id: int

    class Config:
        from_attributes = True


class MemberOut(MemberIn):
    id: int
    code: str
    photo_path: str | None = None
    plates: list[MemberPlateOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ====================================================================
# Cashier / pricing / receipt
# ====================================================================
class ReceiptConfig(BaseModel):
    shop_name: str = Field(default="ลานจอดรถ", max_length=120)
    # เงื่อนไขการจอด: สูงสุด 10 บรรทัด บรรทัดละ ≤60 ตัวอักษร
    conditions: list[str] = Field(
        default_factory=lambda: [
            "กรุณาจอดในช่องที่กำหนด",
            "ห้ามจอดขวางทางเข้า-ออก",
            "ทางลานจอดไม่รับผิดชอบกรณีสูญหาย",
            "กรุณาเก็บสลิปไว้แสดงเมื่อออก",
        ]
    )

    @field_validator("conditions")
    @classmethod
    def _clean_conditions(cls, v: list[str]) -> list[str]:
        lines = [str(s).strip()[:60] for s in (v or []) if str(s).strip()]
        return lines[:10]


class CollectIn(BaseModel):
    license_plate: str
    vehicle_type: str | None = None
    member_level: str = "visitor"
    entry_time: datetime | None = None
    exit_time: datetime | None = None
    duration_min: int = 0
    fee: float = 0
    # ส่วนลด + ตราประทับ (cashier กรอกในขาออก)
    discount: float = 0
    stamp_code: str | None = None
    stamp_name: str | None = None
    received: float | None = None
    note: str | None = None
    # event ขาเข้า/ขาออกที่บิลนี้อ้างถึง (ได้มาจาก /quote) — ใช้กันเก็บเงินรอบเดิมซ้ำ
    entry_event_id: int | None = None
    exit_event_id: int | None = None


class TransactionOut(BaseModel):
    id: int
    slip_no: str
    license_plate: str
    vehicle_type: str | None = None
    member_level: str
    entry_time: datetime | None = None
    exit_time: datetime
    duration_min: int
    fee: float
    discount: float = 0
    net_fee: float = 0
    stamp_code: str | None = None
    stamp_name: str | None = None
    received: float | None = None
    note: str | None = None
    paid_by: str | None = None
    shift: str | None = None
    created_at: datetime

    class Config:
        from_attributes = True
