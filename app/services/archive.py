"""Admin-controlled retention. Backup is verified before any live deletion.

Only ANPR history is pruned; accounting and current parking anchors are retained.
Archives live outside /static and are downloadable only through admin endpoints.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import uuid
import zipfile
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from app.config import SNAPSHOT_DIR
from app.database import engine

ROOT = Path(__file__).resolve().parents[2] / "archives"
logger = logging.getLogger(__name__)
LOCK = threading.Lock()


@contextmanager
def connect():
    if engine.url.get_backend_name() != "sqlite":
        raise ValueError("Archive รองรับ SQLite เท่านั้น")
    db = sqlite3.connect(str(Path(engine.url.database).resolve()), timeout=30)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def cutoff(months, now=None):
    # ANPR event_time uses the server's naive local time (anpr_listener).
    now = now or datetime.now()
    year, month = divmod(now.year * 12 + now.month - 1 - months, 12)
    return now.replace(year=year, month=month + 1,
                       day=min(now.day, calendar.monthrange(year, month + 1)[1]))


def config(db):
    row = db.execute("SELECT value FROM system_settings WHERE key='archive_config'").fetchone()
    return json.loads(row[0]) if row else {"enabled": False, "months": 6}


def save_config(enabled, months):
    with connect() as db:
        db.execute("INSERT INTO system_settings(key,value,updated_at) VALUES(?,?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                   ("archive_config", json.dumps({"enabled": enabled, "months": months}), datetime.utcnow()))


# Keep latest ID (occupancy), latest entrance (quotation), and all billed events.
# This also leaves the highest event ID present, avoiding SQLite row-id reuse.
ELIGIBLE = """
SELECT e.* FROM anpr_events e WHERE e.event_time < ?
AND e.id NOT IN (SELECT MAX(id) FROM anpr_events GROUP BY license_plate)
AND e.id NOT IN (SELECT MAX(id) FROM anpr_events
 WHERE direction='in' OR camera_key IN ('entry','car_entry','mc_entry') GROUP BY license_plate)
AND NOT EXISTS (SELECT 1 FROM anpr_events latest_in
 WHERE latest_in.license_plate=e.license_plate
 AND (latest_in.direction='in' OR latest_in.camera_key IN ('entry','car_entry','mc_entry'))
 AND latest_in.event_time=e.event_time
 AND latest_in.event_time=(SELECT MAX(i.event_time) FROM anpr_events i
  WHERE i.license_plate=e.license_plate
  AND (i.direction='in' OR i.camera_key IN ('entry','car_entry','mc_entry'))))
AND NOT EXISTS (SELECT 1 FROM parking_transactions p
 WHERE p.entry_event_id=e.id OR p.exit_event_id=e.id
 OR (p.license_plate=e.license_plate AND (p.entry_time=e.event_time OR p.exit_time=e.event_time)))
"""


def status():
    with connect() as db:
        cfg = config(db)
        before = cutoff(cfg["months"]).isoformat(" ")
        count = db.execute("SELECT COUNT(*) FROM (" + ELIGIBLE + ")", (before,)).fetchone()[0]
    return {**cfg, "cutoff_local": before, "eligible_events": count,
            "due": cfg["enabled"] and count > 0, "archive_folder": str(ROOT)}


def snapshot_path(value):
    if not value or not value.startswith("/static/snapshots/"):
        return None
    root = Path(SNAPSHOT_DIR).resolve()
    path = (root / value[len('/static/snapshots/'):]).resolve()
    if not path.is_relative_to(root) or path == root:
        return None
    return path


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def folder(job):
    if not re.fullmatch(r"[a-f0-9]{32}", job):
        raise ValueError("รหัส Archive ไม่ถูกต้อง")
    return ROOT / job


def write_manifest(path, data):
    tmp = path / "manifest.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path / "manifest.json")


def history():
    items = []
    for path in ROOT.glob("*/manifest.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            items.append({k: v for k, v in data.items() if k != "images"})
        except (OSError, ValueError):
            logger.exception("Unreadable archive manifest %s", path)
    return sorted(items, key=lambda x: x["created_at"], reverse=True)


@contextmanager
def exclusive():
    ROOT.mkdir(parents=True, exist_ok=True)
    if not LOCK.acquire(blocking=False):
        raise ValueError("มีงาน Archive กำลังทำงานอยู่")
    # OS file lock is released even when the process crashes (including multiple workers).
    handle = (ROOT / "archive.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            if not handle.read(1):
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        handle.close()
        LOCK.release()


def prepare(actor):
    from openpyxl import Workbook, load_workbook
    from openpyxl.cell import WriteOnlyCell

    with exclusive():
        job = uuid.uuid4().hex
        path = folder(job)
        path.mkdir()
        manifest = {"id": job, "created_at": datetime.utcnow().isoformat(), "actor": actor,
                    "state": "preparing"}
        write_manifest(path, manifest)
        try:
            with connect() as src, closing(sqlite3.connect(path / "database.db")) as backup:
                cfg = config(src)
                if not cfg["enabled"]:
                    raise ValueError("กรุณาเปิดใช้งาน Archive ก่อน")
                src.backup(backup, pages=256)
                if backup.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("ตรวจสอบฐานข้อมูลสำรองไม่ผ่าน")
            before = cutoff(cfg["months"]).isoformat(" ")
            manifest.update(months=cfg["months"], cutoff_local=before)
            with closing(sqlite3.connect(path / "database.db")) as backup, \
                    closing(sqlite3.connect(path / "selection.db")) as selected:
                backup.row_factory = sqlite3.Row
                selected.execute("CREATE TABLE selected(id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
                book = Workbook(write_only=True)
                sheet = None
                total = 0
                images = {}
                for row in backup.execute(ELIGIBLE + " ORDER BY e.id", (before,)):
                    if total % 1000000 == 0:
                        sheet = book.create_sheet(f"events_{total // 1000000 + 1}")
                        sheet.append(list(row.keys()))
                    # Force string cells: registrations and other user text are never formulas.
                    cells = []
                    for value in row:
                        cell = WriteOnlyCell(sheet, value=value)
                        if isinstance(value, str):
                            cell.data_type = "s"
                        cells.append(cell)
                    sheet.append(cells)
                    selected.execute("INSERT INTO selected VALUES(?,?)",
                                     (row["id"], json.dumps(dict(row), ensure_ascii=False)))
                    for field in ("snapshot_path", "plate_image_path"):
                        value = row[field]
                        if value:
                            images[value] = {"status": "pending"}
                    total += 1
                if not total:
                    raise ValueError("ไม่มีรายการที่สามารถ Archive ได้")
                for ws in book.worksheets:
                    ws.close()
                book.save(path / "events.xlsx")
                selected.commit()
            # Reopen the workbook and count rows before approving cleanup.
            check = load_workbook(path / "events.xlsx", read_only=True)
            count = sum(sum(1 for _ in sheet.rows) - 1 for sheet in check.worksheets)
            check.close()
            if count != total:
                raise ValueError("จำนวนรายการใน Excel ไม่ตรงกับชุด Archive")
            with zipfile.ZipFile(path / "snapshots.zip", "w", zipfile.ZIP_STORED, allowZip64=True) as z:
                for value, item in images.items():
                    source = snapshot_path(value)
                    if source is None:
                        item["status"] = "unsafe_path_skipped"
                    elif not source.is_file():
                        item["status"] = "missing_before_backup"
                    else:
                        name = source.relative_to(Path(SNAPSHOT_DIR).resolve()).as_posix()
                        checksum = digest(source)
                        z.write(source, name)
                        with z.open(name) as stream:
                            copied = hashlib.file_digest(stream, "sha256").hexdigest()
                        if checksum != copied or digest(source) != checksum:
                            raise ValueError("Snapshot เปลี่ยนระหว่างสำรอง กรุณาลองใหม่")
                        item.update(status="backed_up", sha256=checksum)
                if z.testzip() is not None:
                    raise ValueError("ตรวจสอบ Snapshot ZIP ไม่ผ่าน")
            manifest.update(state="ready", events=total, images=images,
                            snapshot_files=sum(v["status"] == "backed_up" for v in images.values()),
                            missing_files=sum(v["status"] != "backed_up" for v in images.values()))
            manifest["files"] = {name: {"sha256": digest(path / name), "bytes": (path / name).stat().st_size}
                                 for name in ("database.db", "selection.db", "events.xlsx", "snapshots.zip")}
            write_manifest(path, manifest)
            logger.info("Archive ready id=%s events=%s actor=%s", job, total, actor)
            return {k: v for k, v in manifest.items() if k != "images"}
        except Exception as exc:
            manifest.update(state="failed", error=str(exc))
            write_manifest(path, manifest)
            raise


def cleanup(job, actor):
    with exclusive():
        path = folder(job)
        manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        if manifest["state"] not in ("ready", "cleaning", "partial"):
            raise ValueError("ชุดนี้ไม่พร้อมลบ หรือทำเสร็จแล้ว")
        for name, info in manifest["files"].items():
            if digest(path / name) != info["sha256"]:
                raise ValueError("ไฟล์สำรองเปลี่ยนแปลง/เสียหาย ยกเลิกการลบ")
        manifest.update(state="cleaning", cleanup_actor=actor)
        write_manifest(path, manifest)
        deleted = 0
        # BEGIN IMMEDIATE prevents concurrent payment/event updates while eligibility is checked.
        with connect() as db, closing(sqlite3.connect(path / "selection.db")) as selected:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TEMP TABLE eligible(id INTEGER PRIMARY KEY)")
            db.execute("INSERT INTO eligible SELECT id FROM (" + ELIGIBLE + ")", (manifest["cutoff_local"],))
            for ident, encoded in selected.execute("SELECT id,data FROM selected"):
                row = db.execute("SELECT * FROM anpr_events WHERE id=? AND id IN (SELECT id FROM eligible)", (ident,)).fetchone()
                if row is not None and dict(row) == json.loads(encoded):
                    db.execute("DELETE FROM anpr_events WHERE id=?", (ident,))
                    deleted += 1
        # Delete only individually verified files, never a whole snapshot folder.
        removed, errors = 0, []
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for value, item in manifest["images"].items():
                if item["status"] != "backed_up":
                    continue
                if db.execute("SELECT 1 FROM anpr_events WHERE snapshot_path=? OR plate_image_path=? LIMIT 1", (value, value)).fetchone():
                    continue
                source = snapshot_path(value)
                try:
                    if source and source.is_file():
                        if digest(source) != item["sha256"]:
                            errors.append("ไฟล์เปลี่ยนแปลง: " + value)
                            continue
                        source.unlink()
                        removed += 1
                except OSError as exc:
                    errors.append(f"{value}: {exc}")
        manifest.update(state="partial" if errors else "completed", completed_at=datetime.utcnow().isoformat(),
                        deleted_events=manifest.get("deleted_events", 0) + deleted,
                        deleted_snapshots=manifest.get("deleted_snapshots", 0) + removed, errors=errors)
        write_manifest(path, manifest)
        logger.info("Archive cleanup id=%s events=%s snapshots=%s errors=%s actor=%s", job, deleted, removed, len(errors), actor)
        return {k: v for k, v in manifest.items() if k != "images"}
