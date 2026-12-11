"""
Maintenance service — Backup / Restore / Reset
===============================================
ระบบรีเซ็ต (เมนู "ตั้งค่าระบบรีเซ็ต" ฝั่งแอดมิน) — หลักการสำคัญ:

  *** ทุกครั้งก่อนรีเซ็ต/กู้คืน จะสร้าง Backup .db แล้ว "ตรวจสอบให้ผ่าน" ก่อนเสมอ ***
  *** ถ้า Backup หรือ verify ไม่ผ่าน → ยกเลิกทันที ไม่แตะข้อมูลเด็ดขาด ***

Backup ใช้ SQLite Online Backup API (conn.backup) — ปลอดภัยแม้ระบบกำลังใช้งานอยู่
(ไม่ใช่ copy ไฟล์ดิบ ๆ ที่อาจได้ไฟล์ครึ่ง ๆ กลาง ๆ)

ขอบเขตรีเซ็ต (scope):
  - financial : ล้างการปิดกะ/ส่งยอด (shift_submissions) + ปลดล็อกสลิป — สลิป+เข้าออกอยู่ครบ
  - occupancy : ลบเฉพาะ event รอบที่ยังค้าง (รถที่ยังอยู่ในลาน) → ที่จอดว่าง, ประวัติจบรอบอยู่ครบ
  - reuse     : ล้าง เข้าออก+สลิป+ปิดกะ+แจ้งซ่อม — เก็บ กล้อง/ผู้ใช้/สมาชิก/ทะเบียน/ตั้งค่า/ประวัติชำระ
"""
from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path

from sqlalchemy import text

from app.config import CAMERA_DIRECTION, DB_PATH
from app.database import engine

logger = logging.getLogger(__name__)

BACKUP_DIR = Path(DB_PATH).parent / "backups"

# ตารางที่ต้องมีครบใน DB ที่ถูกต้อง (ใช้ verify backup)
EXPECTED_TABLES = {
    "anpr_events", "parking_transactions", "shift_submissions", "member_payments",
    "equipment_logs", "members", "plate_list", "stamps", "camera_configs",
    "users", "system_settings",
}


# ====================================================================
# Backup / Verify
# ====================================================================
def _verify_db(path: str | Path) -> tuple[bool, str]:
    """เปิดไฟล์ .db แล้วตรวจ integrity + ตารางครบไหม — คืน (ok, message)"""
    try:
        con = sqlite3.connect(str(path))
        try:
            cur = con.cursor()
            integrity = cur.execute("PRAGMA integrity_check").fetchone()
            tables = {r[0] for r in cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001
        return False, f"เปิดไฟล์ไม่ได้: {e}"
    if not integrity or integrity[0] != "ok":
        return False, f"integrity_check = {integrity[0] if integrity else '?'}"
    missing = EXPECTED_TABLES - tables
    if missing:
        return False, f"ตารางไม่ครบ: {', '.join(sorted(missing))}"
    return True, "ok"


def create_backup(reason: str = "manual") -> dict:
    """สร้าง backup ด้วย SQLite Online Backup API + verify — คืน dict ข้อมูลไฟล์
    raise RuntimeError ถ้า backup/verify ไม่ผ่าน (caller ต้อง "ห้ามรีเซ็ต")
    """
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    safe_reason = "".join(c for c in reason if c.isalnum() or c in "-_") or "manual"
    name = f"anpr_{safe_reason}_{ts}.db"
    dest = BACKUP_DIR / name

    src = sqlite3.connect(str(DB_PATH))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)          # copy ทุก page — ปลอดภัยแม้มี connection อื่นเปิดอยู่
    except Exception as e:       # noqa: BLE001
        dst.close(); src.close()
        _safe_unlink(dest)
        raise RuntimeError(f"สร้าง backup ไม่สำเร็จ: {e}") from e
    finally:
        try:
            dst.close(); src.close()
        except Exception:  # noqa: BLE001
            pass

    ok, msg = _verify_db(dest)
    if not ok:
        _safe_unlink(dest)
        raise RuntimeError(f"ตรวจสอบ backup ไม่ผ่าน: {msg}")

    logger.info("Backup created + verified: %s (%d bytes)", name, dest.stat().st_size)
    return {
        "name": name,
        "size": dest.stat().st_size,
        "created_at": ts,
        "reason": reason,
    }


def _safe_unlink(p: Path) -> None:
    try:
        p.unlink()
    except Exception:  # noqa: BLE001
        pass


def list_backups() -> list[dict]:
    """ลิสต์ไฟล์ backup ทั้งหมด (ล่าสุดก่อน)"""
    if not BACKUP_DIR.exists():
        return []
    out = []
    for f in BACKUP_DIR.glob("*.db"):
        st = f.stat()
        out.append({
            "name": f.name,
            "size": st.st_size,
            "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
            "mtime": st.st_mtime,
        })
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out


def backup_path(name: str) -> Path | None:
    """คืน path ของ backup (กัน path traversal) — None ถ้าไม่พบ/ไม่ถูกต้อง"""
    if "/" in name or "\\" in name or ".." in name or not name.endswith(".db"):
        return None
    p = BACKUP_DIR / name
    return p if p.exists() else None


def restore_backup(name: str) -> dict:
    """กู้คืนจาก backup — สำรองสถานะปัจจุบันก่อน (safety) แล้วเขียน backup ทับ live DB
    ผ่าน Online Backup API + dispose engine ให้ query ใหม่เห็นข้อมูลที่กู้คืน
    """
    src_path = backup_path(name)
    if not src_path:
        raise FileNotFoundError(f"ไม่พบไฟล์ backup: {name}")
    ok, msg = _verify_db(src_path)
    if not ok:
        raise RuntimeError(f"ไฟล์ backup นี้ใช้ไม่ได้: {msg}")

    # สำรองสถานะปัจจุบันก่อนกู้คืน (เผื่อกู้ผิดไฟล์)
    safety = create_backup(reason="before_restore")

    engine.dispose()             # ปล่อย connection ทั้งหมดก่อนเขียนทับ
    src = sqlite3.connect(str(src_path))
    dst = sqlite3.connect(str(DB_PATH))
    try:
        src.backup(dst)          # เขียน page ของ backup ลง live DB
    finally:
        dst.close(); src.close()
    engine.dispose()             # บังคับเชื่อมต่อใหม่ → เห็นข้อมูลที่กู้คืน

    logger.warning("Restored DB from backup: %s (safety=%s)", name, safety["name"])
    return {"restored": name, "safety_backup": safety["name"]}


# ====================================================================
# Reset scopes
# ====================================================================
RESET_SCOPES = {"financial", "occupancy", "reuse"}


def _vacuum() -> None:
    """คืนพื้นที่ไฟล์หลังลบ (VACUUM ต้องรันนอก transaction)"""
    with engine.connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT")
        conn.exec_driver_sql("VACUUM")


def _inside_open_event_ids(conn) -> list[int]:
    """คืน id ของ event "รอบที่ยังค้าง" ของรถที่ยังอยู่ในลาน
    (event หลังจาก 'ขาออก' ครั้งล่าสุดของแต่ละทะเบียน ที่ event ล่าสุดเป็น 'ขาเข้า')
    → ลบแล้วรถออกจากลาน (occupancy = 0) แต่ประวัติรอบที่จบแล้วยังอยู่
    """
    rows = conn.execute(
        text("SELECT id, license_plate, camera_key FROM anpr_events ORDER BY id")
    ).fetchall()
    by_plate: dict[str, list[tuple[int, str | None]]] = {}
    for _id, plate, ck in rows:
        by_plate.setdefault(plate, []).append((_id, CAMERA_DIRECTION.get(ck)))

    to_delete: list[int] = []
    for _plate, evs in by_plate.items():
        if evs[-1][1] != "in":       # event ล่าสุดไม่ใช่ขาเข้า → ออกไปแล้ว ไม่ค้าง
            continue
        last_out_id = 0
        for _id, d in evs:
            if d == "out":
                last_out_id = _id
        to_delete.extend(_id for _id, _d in evs if _id > last_out_id)
    return to_delete


def perform_reset(scope: str) -> dict:
    """รีเซ็ตตาม scope — *สร้าง+verify backup ก่อนเสมอ* ถ้า backup ไม่ผ่าน raise (ไม่รีเซ็ต)"""
    if scope not in RESET_SCOPES:
        raise ValueError(f"scope ไม่ถูกต้อง: {scope}")

    # 1) Backup ก่อน — ถ้าไม่ผ่านจะ raise ที่นี่ → ไม่ไปถึงการลบ
    backup = create_backup(reason=f"before_reset_{scope}")

    # 2) ลบตาม scope (ใน transaction เดียว)
    cleared: dict[str, int] = {}
    with engine.begin() as conn:
        if scope == "financial":
            cleared["สลิปที่ปลดล็อก"] = conn.execute(
                text("UPDATE parking_transactions SET shift_submission_id = NULL "
                     "WHERE shift_submission_id IS NOT NULL")
            ).rowcount
            cleared["ปิดกะ/ส่งยอด"] = conn.execute(
                text("DELETE FROM shift_submissions")
            ).rowcount

        elif scope == "occupancy":
            ids = _inside_open_event_ids(conn)
            if ids:
                # ลบเป็นชุด ๆ กัน SQL ยาวเกิน
                for i in range(0, len(ids), 500):
                    chunk = ids[i:i + 500]
                    ph = ",".join(str(int(x)) for x in chunk)
                    conn.execute(text(f"DELETE FROM anpr_events WHERE id IN ({ph})"))
            cleared["รถค้าง/สแกนรวน (event)"] = len(ids)

        elif scope == "reuse":
            for label, tbl in [
                ("เข้า-ออก", "anpr_events"),
                ("สลิป/ธุรกรรม", "parking_transactions"),
                ("ปิดกะ/ส่งยอด", "shift_submissions"),
                ("แจ้งซ่อม", "equipment_logs"),
            ]:
                cleared[label] = conn.execute(text(f"DELETE FROM {tbl}")).rowcount

    # 3) คืนพื้นที่ไฟล์
    try:
        _vacuum()
    except Exception as e:  # noqa: BLE001
        logger.warning("VACUUM after reset failed (ไม่กระทบข้อมูล): %s", e)

    logger.warning("Reset done: scope=%s cleared=%s backup=%s", scope, cleared, backup["name"])
    return {"scope": scope, "cleared": cleared, "backup": backup}
