"""
ORM Models สำหรับเก็บข้อมูล ANPR event และ allow/block list
"""
from datetime import datetime
from sqlalchemy import ForeignKey, String, Integer, DateTime, Float, Boolean, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class AnprEvent(Base):
    """บันทึก event การอ่านป้ายทะเบียนจากกล้อง"""
    __tablename__ = "anpr_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    camera_key: Mapped[str] = mapped_column(String(16), index=True)
    camera_name: Mapped[str] = mapped_column(String(64))
    camera_ip: Mapped[str] = mapped_column(String(64))
    license_plate: Mapped[str] = mapped_column(String(32), index=True)
    plate_color: Mapped[str | None] = mapped_column(String(32), nullable=True)
    direction: Mapped[str | None] = mapped_column(String(16), nullable=True)
    confidence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lane: Mapped[int | None] = mapped_column(Integer, nullable=True)
    country: Mapped[str | None] = mapped_column(String(32), nullable=True)
    vehicle_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    vehicle_color: Mapped[str | None] = mapped_column(String(32), nullable=True)
    event_time: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    snapshot_path: Mapped[str | None] = mapped_column(String(256), nullable=True)
    plate_image_path: Mapped[str | None] = mapped_column(String(256), nullable=True)
    raw_xml: Mapped[str | None] = mapped_column(Text, nullable=True)
    list_status: Mapped[str] = mapped_column(String(16), default="unknown")
    gate_opened: Mapped[bool] = mapped_column(Boolean, default=False)


class PlateList(Base):
    """Whitelist / Blacklist ป้ายทะเบียน
    ผูกกับ Member ได้ (1 สมาชิก = หลายทะเบียน) — หรือ standalone (visitor walk-in)
    """
    __tablename__ = "plate_list"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    license_plate: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    list_type: Mapped[str] = mapped_column(String(16))  # "allow" / "block"
    # ประเภทสมาชิก: vip / member / visitor (ใช้กับ allow list)
    member_type: Mapped[str] = mapped_column(String(16), default="member")
    owner_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # FK ไป members table (nullable — รถที่ไม่ผูกสมาชิก เช่น visitor)
    member_id: Mapped[int | None] = mapped_column(
        ForeignKey("members.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # ข้อมูลเสริมของรถคันนี้ (กรณีสมาชิก 1 คนมีหลายคัน — แยกข้อมูลรายคันได้)
    province: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vehicle_type: Mapped[str | None] = mapped_column(String(32), nullable=True)  # car / motorcycle
    vehicle_brand: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vehicle_color: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    member = relationship("Member", back_populates="plates")


class Member(Base):
    """สมาชิก/ผู้พักอาศัย — 1 คน มีหลายทะเบียนรถได้ (1:N กับ PlateList)
    UI หน้า admin → ลงทะเบียนสมาชิก + รถ
    """
    __tablename__ = "members"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # รหัสสมาชิก auto-generated เช่น MEM0001
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(128))
    # ข้อมูลที่อยู่ (เหมาะกับคอนโด/หมู่บ้าน)
    room: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    id_card: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    # เลขบัตร RFID (ZKTeco CR20E) — แตะบัตรเพื่อ trigger กล้องมอเตอร์ไซค์ถ่าย+อ่านป้าย
    card_no: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    email: Mapped[str | None] = mapped_column(String(128), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    photo_path: Mapped[str | None] = mapped_column(String(256), nullable=True)
    # member_type: vip / member / visitor — ใช้ในการคิดราคา/ส่วนลด
    member_type: Mapped[str] = mapped_column(String(16), default="member")
    # list_type: allow / block — เผื่อ block สมาชิกชั่วคราว
    list_type: Mapped[str] = mapped_column(String(16), default="allow")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    plates = relationship("PlateList", back_populates="member", cascade="save-update")


class User(Base):
    """Admin user สำหรับ login เข้าหลังบ้าน"""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    full_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    role: Mapped[str] = mapped_column(String(16), default="admin")  # admin / user
    # กะเริ่มต้นของผู้ใช้: day (กะเช้า) / night (กะดึก) — ใช้อ้างอิงในรายงาน
    shift: Mapped[str] = mapped_column(String(16), default="day")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_login: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CameraConfig(Base):
    """ตั้งค่ากล้องทุกตัวเก็บใน DB (แก้ผ่าน UI ได้)"""
    __tablename__ = "camera_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(16), unique=True, index=True)  # "entry" / "exit"
    name: Mapped[str] = mapped_column(String(64))
    ip: Mapped[str] = mapped_column(String(64))
    port: Mapped[int] = mapped_column(Integer, default=80)
    username: Mapped[str] = mapped_column(String(64), default="admin")
    password: Mapped[str] = mapped_column(String(128))
    model: Mapped[str] = mapped_column(String(64), default="Hikvision DS-TMC200-E1")
    # RTSP URL สำหรับดูภาพสด (auto-discover ผ่านปุ่มในหน้า Settings) — ว่าง = ยังไม่ตั้ง
    rtsp_url: Mapped[str | None] = mapped_column(String(256), nullable=True)
    channel: Mapped[int] = mapped_column(Integer, default=1)
    barrier_gate_num: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_open_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    # กล้อง Hikvision DS-TMC200-E1 push ผลอ่านป้ายมาเองที่ /hikvision/event/<key> (ISAPI)
    # field นี้คงไว้เพื่อ backward-compat ของ schema/UI เดิม
    detection_mode: Mapped[str] = mapped_column(String(16), default="push")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class ParkingTransaction(Base):
    """บันทึกการเก็บเงินค่าจอด (ออกใบสลิป) — ใช้ทำรายงานรายได้"""
    __tablename__ = "parking_transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slip_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    license_plate: Mapped[str] = mapped_column(String(32), index=True)
    vehicle_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    member_level: Mapped[str] = mapped_column(String(16), default="visitor")
    entry_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    exit_time: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    duration_min: Mapped[int] = mapped_column(Integer, default=0)
    fee: Mapped[float] = mapped_column(Float, default=0)
    # ส่วนลด + ตราประทับ (กรอกในขาออก) — ใช้รายงาน admin
    discount: Mapped[float] = mapped_column(Float, default=0)
    net_fee: Mapped[float] = mapped_column(Float, default=0)
    stamp_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    stamp_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    received: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    paid_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # กะที่เก็บเงินจริง (มาจากกะที่เลือกตอน login) — ใช้แยกยอดในรายงาน
    shift: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # ผูกกับการ "ส่งยอด" (ShiftSubmission) — NULL = ยังไม่ส่ง (อยู่ในกะที่กำลังเปิด)
    shift_submission_id: Mapped[int | None] = mapped_column(
        ForeignKey("shift_submissions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # event ขาเข้า/ขาออกที่บิลนี้ "ใช้ไปแล้ว" — กันรอบจอดเดิมถูกเก็บเงินซ้ำได้ไม่จำกัด
    # (เดิมบิลไม่ผูกกับ event เลย ทำให้ quote หา entry ล่าสุดเจอตัวเดิมซ้ำทุกครั้งที่ป้ายนี้โผล่ที่ตู้ขาออก)
    entry_event_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    exit_event_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class ShiftSubmission(Base):
    """การ "ส่งยอด" ปิดกะของพนักงานเก็บเงิน — รวมบิลที่ยังไม่ส่งของคนนั้นเป็น 1 ชุด
    แอดมินดูในเมนู "สรุปยอดรายการ": ลิสต์ตามเวลา/กะ → คลิกดูตารางบิลที่ส่งมา
    """
    __tablename__ = "shift_submissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    submitted_by: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    submitted_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # กะที่ส่ง (day/night) — มาจากกะของ session ที่ login
    shift: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # สรุปยอด ณ ตอนส่ง (snapshot กันยอดเพี้ยนถ้ามีการแก้ทีหลัง)
    count: Mapped[int] = mapped_column(Integer, default=0)
    total_fee: Mapped[float] = mapped_column(Float, default=0)        # ก่อนลด
    total_discount: Mapped[float] = mapped_column(Float, default=0)
    total_net: Mapped[float] = mapped_column(Float, default=0)        # ยอดสุทธิที่ส่ง
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # ช่วงเวลาบิลที่ครอบคลุม (บิลแรก..บิลสุดท้าย) — ไว้แสดงในลิสต์
    period_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class MemberPayment(Base):
    """บันทึกการชำระเงินรายเดือนของสมาชิก
    1 record = 1 งวด (1 เดือน) ที่สมาชิก paid
    ใช้ตรวจสอบสถานะ:
      - ถ้า latest paid period < เดือนปัจจุบัน → ค้างชำระ (ระงับสิทธิ์ → คิดราคา visitor)
    """
    __tablename__ = "member_payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), index=True
    )
    # งวดที่ชำระ — รูปแบบ "YYYY-MM" (เช่น "2026-06")
    period: Mapped[str] = mapped_column(String(7), index=True)
    amount: Mapped[float] = mapped_column(Float, default=0)
    paid_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    paid_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    slip_no: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Stamp(Base):
    """ตราประทับ (Stamp/Coupon) — ของพันธมิตร/ห้องในคอนโด ฯลฯ
    ใช้ในการให้ส่วนลด/ชั่วโมงจอดฟรี ตอนแคชเชียร์เก็บเงิน
    """
    __tablename__ = "stamps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # รหัสตราประทับ (เช่น "01", "02") — แสดงในใบสลิป
    code: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    short_name: Mapped[str] = mapped_column(String(64))
    full_name: Mapped[str] = mapped_column(String(256))
    free_hours: Mapped[float] = mapped_column(Float, default=1.0)  # ชั่วโมงจอดฟรี
    # โลโก้/รูปตราประทับของร้าน — แสดงด้านบนหน้าปริ้นรายงานตราประทับ
    logo_path: Mapped[str | None] = mapped_column(String(256), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class EquipmentLog(Base):
    """บันทึกแจ้งซ่อม/อุปกรณ์เสีย (กล้อง/ไม้กั้น/อื่น ๆ) — เมนู manual ข้อ 8"""
    __tablename__ = "equipment_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device: Mapped[str] = mapped_column(String(64))          # กล้องเข้า / กล้องออก / ไม้กั้น / อื่นๆ
    title: Mapped[str] = mapped_column(String(256))          # อาการ/หัวข้อ
    severity: Mapped[str] = mapped_column(String(16), default="medium")  # low/medium/high
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open/fixed
    reported_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    fixed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class SystemSetting(Base):
    """ค่า config ทั่วไป (key-value store)"""
    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )
