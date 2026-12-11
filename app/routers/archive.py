"""Retention administration; never run cleanup from a GET or timer."""
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.models import User
from app.services import archive as service
from app.services.auth import require_admin

router = APIRouter(prefix="/api/admin/archive", tags=["archive"], dependencies=[Depends(require_admin)])
logger = logging.getLogger(__name__)


class Settings(BaseModel):
    enabled: bool = False
    months: int = Field(default=6, ge=1, le=120)


class Confirm(BaseModel):
    confirmation: str


@router.get("/status")
def status():
    return service.status()


@router.put("/settings")
def settings(payload: Settings):
    service.save_config(payload.enabled, payload.months)
    return service.status()


@router.get("/history")
def history():
    return {"items": service.history()}


@router.post("/prepare")
def prepare(user: User = Depends(require_admin)):
    try:
        return service.prepare(user.username)
    except Exception as exc:
        logger.exception("Archive preparation failed")
        raise HTTPException(400, f"สำรองไม่สำเร็จ ยังไม่ลบข้อมูล: {exc}") from exc


@router.post("/{job}/cleanup")
def cleanup(job: str, payload: Confirm, user: User = Depends(require_admin)):
    if payload.confirmation != "ARCHIVE":
        raise HTTPException(400, "พิมพ์ ARCHIVE เพื่อยืนยัน")
    try:
        return service.cleanup(job, user.username)
    except Exception as exc:
        logger.exception("Archive cleanup failed id=%s", job)
        raise HTTPException(400, f"ดำเนินการไม่ครบ กรุณาตรวจประวัติและลองต่อจากชุดเดิม: {exc}") from exc


@router.get("/{job}/download/{name}")
def download(job: str, name: str):
    if name not in {"database.db", "events.xlsx", "snapshots.zip", "manifest.json", "selection.db"}:
        raise HTTPException(404)
    try:
        path = service.folder(job) / name
    except ValueError as exc:
        raise HTTPException(404) from exc
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, filename=f"archive_{job[:8]}_{name}")
