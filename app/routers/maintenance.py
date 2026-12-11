"""
Maintenance / System Reset API (admin only) — เมนู "ตั้งค่าระบบรีเซ็ต"
=====================================================================
ทุก endpoint ต้องเป็น admin — และการรีเซ็ต/กู้คืน "สำรอง+ตรวจสอบ backup ก่อนเสมอ"
(ถ้า backup ไม่ผ่าน จะ raise → ไม่แตะข้อมูล)
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.models import User
from app.services import maintenance as mt
from app.services.auth import require_admin

router = APIRouter(prefix="/api/admin/maintenance", tags=["maintenance"])


class ResetIn(BaseModel):
    scope: str          # financial | occupancy | reuse
    confirm: bool = False


class RestoreIn(BaseModel):
    name: str


@router.get("/backups")
def get_backups(_: User = Depends(require_admin)):
    return {"items": mt.list_backups()}


@router.post("/backup")
def make_backup(_: User = Depends(require_admin)):
    """สร้าง backup ตอนนี้เลย (แมนนวล)"""
    try:
        return {"ok": True, **mt.create_backup(reason="manual")}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"Backup ไม่สำเร็จ: {e}")


@router.get("/backups/{name}/download")
def download_backup(name: str, _: User = Depends(require_admin)):
    p = mt.backup_path(name)
    if not p:
        raise HTTPException(404, "ไม่พบไฟล์ backup")
    return FileResponse(str(p), filename=name, media_type="application/octet-stream")


@router.post("/reset")
def reset(payload: ResetIn, _: User = Depends(require_admin)):
    """รีเซ็ตตาม scope — backup+verify ก่อนเสมอ, backup ไม่ผ่าน = ไม่รีเซ็ต"""
    if payload.scope not in mt.RESET_SCOPES:
        raise HTTPException(400, "scope ไม่ถูกต้อง")
    if not payload.confirm:
        raise HTTPException(400, "ต้องยืนยัน (confirm=true)")
    try:
        return {"ok": True, **mt.perform_reset(payload.scope)}
    except Exception as e:  # noqa: BLE001
        # backup ล้มเหลว หรือ error อื่น → ข้อมูลยังไม่ถูกแตะ (backup ทำก่อนลบ)
        raise HTTPException(500, f"รีเซ็ตไม่สำเร็จ (ไม่มีการเปลี่ยนแปลงข้อมูล): {e}")


@router.post("/restore")
def restore(payload: RestoreIn, _: User = Depends(require_admin)):
    """กู้คืนจาก backup — สำรองสถานะปัจจุบันก่อน แล้วเขียนทับ live DB"""
    try:
        return {"ok": True, **mt.restore_backup(payload.name)}
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"กู้คืนไม่สำเร็จ: {e}")
