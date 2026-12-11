"""
System settings API
====================
- /api/settings/server-address (GET/PUT) -> ที่อยู่ของเครื่อง server ที่กล้องจะ push เข้ามา

เก็บใน SystemSetting (key-value): server_ip, server_port
ใช้ประกอบ Push URL ในหน้า settings (กล้องต้อง push มาที่ IP จริงของ server ในวง LAN
ไม่ใช่ localhost ของตัวกล้องเอง)
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import date, datetime
from pathlib import Path

from fastapi import APIRouter, Body, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import LOW_CONFIDENCE_THRESHOLD
from app.database import get_db
from app.models import Member, PlateList, SystemSetting, User
from app.schemas import ReceiptConfig
from app.services import camera_vendor
from app.services.auth import get_current_user, require_admin
from app.services.pricing import load_discount, load_pricing, load_receipt

router = APIRouter(prefix="/api/settings", tags=["settings"])


class ServerAddressIn(BaseModel):
    server_ip: str = Field(default="", max_length=128)
    server_port: int = Field(default=8000, ge=1, le=65535)


def _get_setting(db: Session, key: str, default: str) -> str:
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    return row.value if row and row.value else default


def _runtime_port() -> int:
    """พอร์ตที่ server รันจริง (ส่งมาจาก start_server.py ผ่าน env) — ใช้เป็นค่าเริ่มต้น
    ของ 'ที่อยู่ Server' เมื่อ admin ยังไม่เคยตั้งค่า เพื่อให้ Push URL ที่แสดงถูกต้องเสมอ
    """
    try:
        return int(os.getenv("ANPR_RUNTIME_PORT", "8000") or 8000)
    except (TypeError, ValueError):
        return 8000


def _set_setting(db: Session, key: str, value: str):
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if row:
        row.value = value
    else:
        db.add(SystemSetting(key=key, value=value))


@router.get("/server-address")
def get_server_address(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {
        "server_ip": _get_setting(db, "server_ip", ""),
        "server_port": int(_get_setting(db, "server_port", str(_runtime_port()))),
    }


@router.put("/server-address")
def set_server_address(
    payload: ServerAddressIn,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _set_setting(db, "server_ip", payload.server_ip.strip())
    _set_setting(db, "server_port", str(payload.server_port))
    db.commit()
    return {"ok": True, **payload.model_dump()}


# ============================================================
# Device / Camera vendor
# ------------------------------------------------------------
# เลือก "ชุดอุปกรณ์" ของทั้งระบบ — ค่าเดียวคุมทั้งระบบ (ตามที่ตกลงกัน):
#   vendor              = dahua | excelsoo | hikvision
#   barrier_enabled     = สั่งเปิดไม้กั้นจาก server หรือไม่ (ปิด = บันทึกเหตุการณ์อย่างเดียว)
#   trust_list_enabled  = นำทะเบียน VIP/Member ขึ้นไปเก็บในตัวกล้องหรือไม่
# วิธีเปิดไม้กั้น / วิธีนำทะเบียนขึ้น IPC ล็อคตามยี่ห้อที่เลือกโดยอัตโนมัติ (ไม่ให้ตั้งขัดกัน)
# ดูรายละเอียดว่ายี่ห้อไหนทำอะไรได้บ้างที่ app/services/camera_vendor.py
# ============================================================
class DeviceSettingsIn(BaseModel):
    vendor: str = Field(default="", max_length=32)
    barrier_enabled: bool = True
    trust_list_enabled: bool = True


@router.get("/device")
def get_device_settings(
    _: User = Depends(get_current_user),
):
    """ยี่ห้อที่ใช้อยู่ + สวิตช์ไม้กั้น/นำทะเบียนขึ้น IPC + รายชื่อยี่ห้อให้ dropdown

    (ค่าทั้งหมดอ่านผ่าน camera_vendor ซึ่งแคชไว้ 5 วิ — ไม่ต้องใช้ db ตรง ๆ)
    """
    return camera_vendor.capabilities()


@router.put("/device")
def set_device_settings(
    payload: DeviceSettingsIn,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """บันทึกยี่ห้อกล้อง/สวิตช์ — มีผลทันที (ไม่ต้องรีสตาร์ท server)"""
    try:
        caps = camera_vendor.save_settings(
            db,
            vendor=payload.vendor or None,
            barrier_enabled_flag=payload.barrier_enabled,
            trust_list_enabled_flag=payload.trust_list_enabled,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))

    # เปิด/สลับยี่ห้อแล้ว เตะ sync รอบใหม่ทันทีในพื้นหลัง เพื่อให้ทะเบียนที่มีอยู่ขึ้นไปเก็บ
    # ในกล้องชุดใหม่เร็วที่สุด (ไม่ต้องรอรอบ 15 นาที)
    if caps["trust_list_enabled"]:
        camera_vendor.trigger_trust_list_sync_async()

    return caps


# ============================================================
# Pricing rules (กฎคิดเงิน) — GET ทุก role / PUT admin
# ============================================================
@router.get("/pricing")
def get_pricing(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return load_pricing(db)


@router.put("/pricing")
def set_pricing(
    config: dict = Body(...),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _set_setting(db, "pricing_config", json.dumps(config, ensure_ascii=False))
    db.commit()
    return {"ok": True}


# ============================================================
# Discount rules (ส่วนลดตราประทับ %) — GET ทุก role / PUT admin
# โครงสร้าง: { "car": {"vip":100,"member":50,"visitor":25}, "motorcycle": {...} }
# ============================================================
@router.get("/discount")
def get_discount(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return load_discount(db)


@router.put("/discount")
def set_discount(
    config: dict = Body(...),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    # clamp 0–100 กัน input แปลก
    clean = {}
    for vt in ("car", "motorcycle"):
        clean[vt] = {}
        src = config.get(vt) or {}
        for ml in ("vip", "member", "visitor"):
            try:
                v = float(src.get(ml, 0))
            except (TypeError, ValueError):
                v = 0
            clean[vt][ml] = max(0.0, min(100.0, v))
    _set_setting(db, "discount_config", json.dumps(clean, ensure_ascii=False))
    db.commit()
    return {"ok": True, **clean}


# ============================================================
# Receipt / slip header (ตั้งค่าสลิป) — GET ทุก role / PUT admin
# ============================================================
@router.get("/receipt")
def get_receipt(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return load_receipt(db)


@router.put("/receipt")
def set_receipt(
    payload: ReceiptConfig,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _set_setting(db, "receipt_config", json.dumps(payload.model_dump(), ensure_ascii=False))
    db.commit()
    return {"ok": True, **payload.model_dump()}


# ============================================================
# LED sign scene templates (ป้าย LED ในตัวกล้อง) — GET ทุก role / PUT admin
# โครงสร้าง: {"enabled": bool, "scenes": {"registered_in": {...}, "registered_out": {...},
#   "temporary_in": {...}, "temporary_out": {...}, "idle_in": {...}, "idle_out": {...}}}
# ดู app/services/hikvision_led.py::DEFAULT_LED_CONFIG สำหรับ scene ทั้งหมด + placeholder
# ============================================================
@router.get("/led")
def get_led_config(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.services.hikvision_led import load_led_config
    return load_led_config(db)


@router.put("/led")
def set_led_config(
    config: dict = Body(...),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    from app.services.hikvision_led import SCENES, push_idle_to_all_cameras

    clean = {"enabled": bool(config.get("enabled", True)), "scenes": {}}
    scenes_in = config.get("scenes") or {}
    for scene in SCENES:
        src = scenes_in.get(scene) or {}
        clean["scenes"][scene] = {
            "enabled": bool(src.get("enabled", True)),
            "text": str(src.get("text") or "")[:40],    # บรรทัดบน — จอ LED โชว์ได้ไม่กี่สิบตัวอักษร
            "text2": str(src.get("text2") or "")[:40],  # บรรทัดล่าง — ว่าง = คงวันที่-เวลาเดิม
        }
    _set_setting(db, "led_config", json.dumps(clean, ensure_ascii=False))
    db.commit()

    # ข้อความ "ไม่มีรถ" (idle) ไม่มี ANPR event มา trigger ให้ — ต้องยิงตอนบันทึกตรงนี้เลย
    # (พื้นหลัง ไม่บล็อก response) ต่างจาก scene อื่นที่รอ event จริงจากกล้อง
    # ยิงเฉพาะตอนยี่ห้อที่เลือกเป็น Hikvision (ป้าย LED มีเฉพาะกล้องตระกูลนั้น)
    if camera_vendor.current_vendor() == camera_vendor.VENDOR_HIKVISION:
        push_idle_to_all_cameras(db, clean)

    return {"ok": True, **clean}


# ============================================================
# ANPR — เกณฑ์ความมั่นใจการอ่านป้าย (เตือนเคสฝนตก/อ่านไม่ชัด)
# ============================================================
class AnprConfig(BaseModel):
    low_confidence_threshold: int = Field(default=80, ge=0, le=100)
    # ระยะกรองทะเบียนซ้ำ (วินาที) — ป้ายเดิมจากกล้องเดิมภายในช่วงนี้จะถูกข้าม · 0 = ปิด
    dup_filter_seconds: int = Field(default=30, ge=0, le=3600)


def load_low_confidence_threshold(db: Session) -> int:
    """อ่านเกณฑ์ความมั่นใจจาก DB — fallback เป็นค่า default จาก env/config"""
    try:
        return int(_get_setting(db, "low_confidence_threshold", str(LOW_CONFIDENCE_THRESHOLD)))
    except (TypeError, ValueError):
        return LOW_CONFIDENCE_THRESHOLD


@router.get("/anpr")
def get_anpr(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        dup = int(_get_setting(db, "dup_filter_seconds", "30"))
    except (TypeError, ValueError):
        dup = 30
    return {
        "low_confidence_threshold": load_low_confidence_threshold(db),
        "dup_filter_seconds": dup,
    }


@router.put("/anpr")
def set_anpr(
    payload: AnprConfig,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _set_setting(db, "low_confidence_threshold", str(payload.low_confidence_threshold))
    _set_setting(db, "dup_filter_seconds", str(payload.dup_filter_seconds))
    db.commit()
    return {"ok": True, **payload.model_dump()}


# ============================================================
# Site / parking lot info — ชื่อสถานที่, ที่อยู่, ความจุ, เบอร์ติดต่อ
# ============================================================
class SiteConfig(BaseModel):
    site_name: str = Field(default="ลานจอดรถ", max_length=128)
    address: str = Field(default="", max_length=512)
    phone: str = Field(default="", max_length=64)
    tax_id: str = Field(default="", max_length=32)
    capacity_car: int = Field(default=100, ge=0, le=100000)
    capacity_motorcycle: int = Field(default=50, ge=0, le=100000)
    sync_receipt_name: bool = Field(default=True, description="sync shop_name ในสลิป = site_name")
    # เวลาเปิด-ปิดลานจอด (รายวัน) — ข้อ 9
    lot_hours_enabled: bool = Field(default=False)
    lot_open_time: str = Field(default="06:00", max_length=5)   # "HH:MM"
    lot_close_time: str = Field(default="22:00", max_length=5)


@router.get("/site")
def get_site(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {
        "site_name":           _get_setting(db, "site_name", "ลานจอดรถ"),
        "address":             _get_setting(db, "site_address", ""),
        "phone":               _get_setting(db, "site_phone", ""),
        "tax_id":              _get_setting(db, "site_tax_id", ""),
        "capacity_car":        int(_get_setting(db, "car_capacity", "100")),
        "capacity_motorcycle": int(_get_setting(db, "mc_capacity", "50")),
        "sync_receipt_name":   _get_setting(db, "site_sync_receipt", "1") == "1",
        "lot_hours_enabled":   _get_setting(db, "lot_hours_enabled", "0") == "1",
        "lot_open_time":       _get_setting(db, "lot_open_time", "06:00"),
        "lot_close_time":      _get_setting(db, "lot_close_time", "22:00"),
    }


# ============================================================
# Export — ดึงทุกตารางในระบบออกเป็นไฟล์ Excel (.xlsx) ชีตละตาราง (admin only)
# ============================================================
_XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_XLSX_MAX_CELL = 32767  # ขีดจำกัดจำนวนอักขระต่อ cell ของ Excel


def _xlsx_cell(value):
    """แปลงค่าจาก DB ให้เขียนลง cell ได้ — กัน control char / ข้อความยาวเกินลิมิต Excel"""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    if value is None or isinstance(value, (int, float, bool, datetime, date)):
        return value
    s = ILLEGAL_CHARACTERS_RE.sub("", str(value))
    if len(s) > _XLSX_MAX_CELL:
        s = s[: _XLSX_MAX_CELL - 3] + "..."
    return s


@router.get("/export")
def export_all_tables(_: User = Depends(require_admin)):
    """สร้างไฟล์ Excel รวมทุกตารางในระบบ — 1 ชีต = 1 ตาราง (แถวแรกเป็นชื่อคอลัมน์)

    หมายเหตุความปลอดภัย: ไฟล์รวมคอลัมน์ที่ละเอียดอ่อน (users.password_hash,
    camera_configs.password) ตามคำสั่ง export ทุกตาราง — เก็บไฟล์ให้ปลอดภัย
    """
    from openpyxl import Workbook

    from app.database import Base, engine

    wb = Workbook()
    wb.remove(wb.active)  # เอาชีตเปล่าเริ่มต้นออก

    with engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            ws = wb.create_sheet(title=table.name[:31])  # ชื่อชีต Excel จำกัด 31 ตัว
            ws.append([c.name for c in table.columns])
            for row in conn.execute(table.select()):
                ws.append([_xlsx_cell(v) for v in row])
            ws.freeze_panes = "A2"  # ตรึงหัวตาราง

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    fname = f"anpr_export_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    return StreamingResponse(
        buf,
        media_type=_XLSX_MEDIA,
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ============================================================
# Backup / Restore Database (SQLite) — admin only (ข้อ 11)
# ============================================================
_SQLITE_MAGIC = b"SQLite format 3\x00"


@router.get("/backup")
def backup_db(_: User = Depends(require_admin)):
    """ดาวน์โหลดสำเนา DB (snapshot สม่ำเสมอผ่าน sqlite backup API)"""
    from app.config import DB_PATH

    tmp_path = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
    try:
        src = sqlite3.connect(str(DB_PATH))
        dst = sqlite3.connect(tmp_path)
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
        data = Path(tmp_path).read_bytes()
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass

    fname = f"anpr_backup_{datetime.now():%Y%m%d_%H%M%S}.db"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/x-sqlite3",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.post("/restore")
async def restore_db(
    file: UploadFile = File(...),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """กู้คืน DB จากไฟล์ที่อัปโหลด — สำรองของเดิมไว้ก่อนเสมอ
    *** ต้องรีสตาร์ท server หลังกู้คืน ***
    """
    from app.config import DB_PATH
    from app.database import engine

    content = await file.read()
    if not content.startswith(_SQLITE_MAGIC):
        raise HTTPException(400, "ไฟล์ไม่ใช่ฐานข้อมูล SQLite ที่ถูกต้อง")

    # ตรวจว่าไฟล์อ่านได้และมีตารางหลักของระบบ
    tmp_path = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
    try:
        Path(tmp_path).write_bytes(content)
        chk = sqlite3.connect(tmp_path)
        names = {r[0] for r in chk.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        chk.close()
        if "anpr_events" not in names or "camera_configs" not in names:
            raise HTTPException(400, "ไฟล์นี้ไม่ใช่ฐานข้อมูลของระบบ ANPR (ไม่พบตารางหลัก)")

        db.close()
        engine.dispose()  # ปล่อย connection ทั้งหมดก่อนเขียนทับไฟล์

        db_path = Path(DB_PATH)
        # สำรองของเดิม
        bak = db_path.with_name(f"{db_path.stem}.bak-{datetime.now():%Y%m%d_%H%M%S}.db")
        if db_path.exists():
            shutil.copy2(db_path, bak)
        # ลบ WAL/SHM กันค่าค้าง แล้วเขียนทับ
        for suffix in ("-wal", "-shm"):
            side = db_path.with_name(db_path.name + suffix)
            if side.exists():
                side.unlink()
        shutil.move(tmp_path, db_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    return {"ok": True, "backup_saved": bak.name, "restart_required": True}


# ============================================================
# Import — นำเข้าข้อมูล members + plate_list จากไฟล์ Excel (.xlsx) แบบ upsert (admin only)
# ============================================================
# คอลัมน์ที่ไม่ให้ import (ระบบจัดการเอง) — กันชนค่า auto/PK
_IMPORT_SKIP_COLS = {"id", "created_at", "updated_at"}


def _coerce(value, py_type):
    """แปลงค่า cell ตามชนิดคอลัมน์ของ model (รองรับค่าที่ผู้ใช้พิมพ์เองในไฟล์)"""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    if py_type is bool:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "y", "t", "ใช่", "เปิด")
    if py_type is int:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None
    if py_type is float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    if py_type is datetime:
        if isinstance(value, datetime):
            return value
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day)
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                    "%d-%m-%Y %H:%M:%S", "%d-%m-%Y", "%d/%m/%Y"):
            try:
                return datetime.strptime(str(value).strip(), fmt)
            except ValueError:
                continue
        return None
    return str(value).strip()


def _sheet_rows(ws):
    """อ่านชีตเป็น list ของ dict {header: value} — ข้ามแถวว่างทั้งแถว"""
    rows = ws.iter_rows(values_only=True)
    try:
        headers = [str(h).strip() if h is not None else "" for h in next(rows)]
    except StopIteration:
        return []
    out = []
    for raw in rows:
        if raw is None or all(c is None or str(c).strip() == "" for c in raw):
            continue
        out.append({headers[i]: raw[i] for i in range(min(len(headers), len(raw)))})
    return out


def _apply_columns(obj, model, data: dict):
    """เซ็ตค่าจาก dict ลง ORM object เฉพาะคอลัมน์ที่มีจริง (coerce ตามชนิด, ข้าม PK/auto)"""
    col_types = {c.name: c.type.python_type for c in model.__table__.columns}
    for name, py_type in col_types.items():
        if name in _IMPORT_SKIP_COLS or name == "member_id" or name not in data:
            continue
        setattr(obj, name, _coerce(data[name], py_type))


@router.post("/import")
async def import_tables(
    file: UploadFile = File(...),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """นำเข้า members + plate_list จากไฟล์ Excel (ชีตชื่อ 'members' / 'plate_list')

    - upsert: members ตรงกันด้วย `code`, plate_list ตรงด้วย `license_plate`
    - ผูกทะเบียนเข้าสมาชิกได้ผ่านคอลัมน์ `member_code` (แนะนำ) หรือ `member_id`
    - ประมวลผล members ก่อน plate_list เสมอ (เพื่อให้ผูก FK ได้)
    """
    from openpyxl import load_workbook

    from app.routers.members import _next_member_code

    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(400, "กรุณาอัปโหลดไฟล์ .xlsx")

    content = await file.read()
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as e:
        raise HTTPException(400, f"อ่านไฟล์ Excel ไม่ได้: {e}")

    result = {
        "members": {"inserted": 0, "updated": 0, "skipped": 0},
        "plate_list": {"inserted": 0, "updated": 0, "skipped": 0},
        "errors": [],
    }
    code_to_member: dict[str, Member] = {}

    def err(msg: str):
        if len(result["errors"]) < 50:
            result["errors"].append(msg)

    # ---------- 1) members ----------
    if "members" in wb.sheetnames:
        for i, data in enumerate(_sheet_rows(wb["members"]), start=2):
            full_name = (str(data.get("full_name") or "")).strip()
            code = (str(data.get("code") or "")).strip()
            if not full_name:
                result["members"]["skipped"] += 1
                err(f"members แถว {i}: ไม่มี full_name — ข้าม")
                continue
            existing = (
                db.query(Member).filter(Member.code == code).first() if code else None
            )
            if existing:
                _apply_columns(existing, Member, data)
                existing.code = code
                result["members"]["updated"] += 1
                member = existing
            else:
                member = Member()
                _apply_columns(member, Member, data)
                member.code = code or _next_member_code(db)
                db.add(member)
                db.flush()  # ให้ได้ id ก่อน gen code คนถัดไป + ผูก FK
                result["members"]["inserted"] += 1
            if member.code:
                code_to_member[member.code] = member

    # ---------- 2) plate_list ----------
    if "plate_list" in wb.sheetnames:
        for i, data in enumerate(_sheet_rows(wb["plate_list"]), start=2):
            plate = (str(data.get("license_plate") or "")).strip()
            if not plate:
                result["plate_list"]["skipped"] += 1
                err(f"plate_list แถว {i}: ไม่มี license_plate — ข้าม")
                continue

            # หา member ที่จะผูก: member_code ก่อน แล้วค่อย member_id
            member_id = None
            mcode = (str(data.get("member_code") or "")).strip()
            if mcode:
                m = code_to_member.get(mcode) or (
                    db.query(Member).filter(Member.code == mcode).first()
                )
                if m:
                    db.flush()
                    member_id = m.id
                else:
                    err(f"plate_list แถว {i}: ไม่พบสมาชิก code={mcode} — ทะเบียนจะไม่ผูกสมาชิก")
            elif data.get("member_id") not in (None, ""):
                mid = _coerce(data.get("member_id"), int)
                if mid and db.query(Member).filter(Member.id == mid).first():
                    member_id = mid

            existing = (
                db.query(PlateList).filter(PlateList.license_plate == plate).first()
            )
            if existing:
                _apply_columns(existing, PlateList, data)
                existing.license_plate = plate
                if member_id is not None:
                    existing.member_id = member_id
                result["plate_list"]["updated"] += 1
            else:
                row = PlateList()
                _apply_columns(row, PlateList, data)
                row.license_plate = plate
                if not (row.list_type or "").strip():
                    row.list_type = "allow"
                row.member_id = member_id
                db.add(row)
                result["plate_list"]["inserted"] += 1

    db.commit()
    result["ok"] = True
    return result


@router.put("/site")
def set_site(
    payload: SiteConfig,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _set_setting(db, "site_name", payload.site_name.strip())
    _set_setting(db, "site_address", payload.address.strip())
    _set_setting(db, "site_phone", payload.phone.strip())
    _set_setting(db, "site_tax_id", payload.tax_id.strip())
    _set_setting(db, "car_capacity", str(payload.capacity_car))
    _set_setting(db, "mc_capacity", str(payload.capacity_motorcycle))
    _set_setting(db, "site_sync_receipt", "1" if payload.sync_receipt_name else "0")
    _set_setting(db, "lot_hours_enabled", "1" if payload.lot_hours_enabled else "0")
    _set_setting(db, "lot_open_time", payload.lot_open_time.strip() or "06:00")
    _set_setting(db, "lot_close_time", payload.lot_close_time.strip() or "22:00")

    # ถ้าเลือก sync → อัปเดต receipt_config.shop_name ตามชื่อสถานที่
    if payload.sync_receipt_name and payload.site_name.strip():
        rc = load_receipt(db)
        rc["shop_name"] = payload.site_name.strip()
        _set_setting(db, "receipt_config", json.dumps(rc, ensure_ascii=False))

    db.commit()
    return {"ok": True, **payload.model_dump()}
