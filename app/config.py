"""
Configuration
=============
- Default settings สำหรับ seed ครั้งแรกเก็บใน env var
- ค่ากล้องจริงเก็บใน DB (ตาราง camera_configs) แก้ผ่าน UI ได้
- ใช้ load_active_cameras() แทนการอ่าน dict static
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# ====================================================================
# ยี่ห้อกล้องเริ่มต้น — ใช้เฉพาะตอน seed DB ครั้งแรก (ภายหลังแก้ผ่านหน้า Settings ได้
# และค่านั้นเก็บในตาราง system_settings key "camera_vendor")
#   dahua | excelsoo | hikvision
# ====================================================================
DEFAULT_CAMERA_VENDOR = (os.getenv("CAMERA_VENDOR", "hikvision") or "hikvision").strip().lower()
_VENDOR_DEFAULT_MODEL = {
    "dahua": "Dahua ITC413-PW4D",
    "excelsoo": "Excelsoo X83E",
    "hikvision": "Hikvision DS-TMC200-E1",
}
_DEFAULT_CAMERA_MODEL = _VENDOR_DEFAULT_MODEL.get(
    DEFAULT_CAMERA_VENDOR, _VENDOR_DEFAULT_MODEL["hikvision"]
)

# ====================================================================
# Default config — ใช้ seed ครั้งแรกที่ start ระบบ (ตอน DB ยังว่าง)
# ====================================================================
DEFAULT_CAMERAS = [
    {
        "key": "car_entry",
        "name": "รถยนต์ - ขาเข้า",
        "ip": os.getenv("CAR_ENTRY_CAM_IP", "192.168.1.64"),
        "port": int(os.getenv("CAR_ENTRY_CAM_PORT", "80")),
        "username": os.getenv("CAR_ENTRY_CAM_USER", "admin"),
        "password": os.getenv("CAR_ENTRY_CAM_PASS", "Admin@12345"),
        "model": _DEFAULT_CAMERA_MODEL,
        "channel": 1,
        "barrier_gate_num": 1,
        "enabled": True,
        "auto_open_allowed": True,
    },
    {
        "key": "car_exit",
        "name": "รถยนต์ - ขาออก",
        "ip": os.getenv("CAR_EXIT_CAM_IP", "192.168.1.65"),
        "port": int(os.getenv("CAR_EXIT_CAM_PORT", "80")),
        "username": os.getenv("CAR_EXIT_CAM_USER", "admin"),
        "password": os.getenv("CAR_EXIT_CAM_PASS", "Admin@12345"),
        "model": _DEFAULT_CAMERA_MODEL,
        "channel": 1,
        "barrier_gate_num": 1,
        "enabled": True,
        "auto_open_allowed": True,
    },
    {
        "key": "mc_entry",
        "name": "จักรยานยนต์ - ขาเข้า",
        "ip": os.getenv("MC_ENTRY_CAM_IP", "192.168.1.66"),
        "port": int(os.getenv("MC_ENTRY_CAM_PORT", "80")),
        "username": os.getenv("MC_ENTRY_CAM_USER", "admin"),
        "password": os.getenv("MC_ENTRY_CAM_PASS", "Admin@12345"),
        "model": _DEFAULT_CAMERA_MODEL,
        "channel": 1,
        "barrier_gate_num": 1,
        "enabled": True,
        "auto_open_allowed": True,
    },
    {
        "key": "mc_exit",
        "name": "จักรยานยนต์ - ขาออก",
        "ip": os.getenv("MC_EXIT_CAM_IP", "192.168.1.67"),
        "port": int(os.getenv("MC_EXIT_CAM_PORT", "80")),
        "username": os.getenv("MC_EXIT_CAM_USER", "admin"),
        "password": os.getenv("MC_EXIT_CAM_PASS", "Admin@12345"),
        "model": _DEFAULT_CAMERA_MODEL,
        "channel": 1,
        "barrier_gate_num": 1,
        "enabled": True,
        "auto_open_allowed": True,
    },
]

# ====================================================================
# Camera key → ประเภทรถ + ทิศทาง (ใช้ในการนับรถในลานจอด)
# ====================================================================
CAMERA_VEHICLE_TYPE = {
    "car_entry": "car", "car_exit": "car",
    "mc_entry": "motorcycle", "mc_exit": "motorcycle",
    # backward compat
    "entry": "car", "exit": "car",
}
# สมาชิก (member) ที่ "ขาดจ่ายรายเดือน" → ลดเป็น visitor (คิดเงิน/เด้ง popup) หรือไม่
# 1 = เปิด (เดิม — แต่ตัดสินเฉพาะสมาชิกที่เคยมีประวัติจ่ายแล้วขาดงวด ดู membership.is_enforceable_overdue)
# 0 = ปิดทั้งหมด (ลานจอดที่สมาชิกไม่ได้จ่ายรายเดือนผ่านระบบ — รถสมาชิกผ่านฟรีเสมอ)
ENFORCE_MEMBER_OVERDUE = os.getenv("ENFORCE_MEMBER_OVERDUE", "1") != "0"

CAMERA_DIRECTION = {
    "car_entry": "in", "mc_entry": "in", "entry": "in",
    "car_exit": "out", "mc_exit": "out", "exit": "out",
}

# ====================================================================
# Admin user — seed ครั้งแรก
# ====================================================================
DEFAULT_ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
DEFAULT_ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")

# ====================================================================
# Database
# ====================================================================
DB_PATH = BASE_DIR / "app" / "db" / "anpr.db"
DATABASE_URL = f"sqlite:///{DB_PATH}"

SNAPSHOT_DIR = BASE_DIR / "app" / "static" / "snapshots"
SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)

# ====================================================================
# ANPR Listener
# ====================================================================
RECONNECT_DELAY = 5
HTTP_TIMEOUT = 10

# เกณฑ์ความมั่นใจ ANPR (%) — ต่ำกว่านี้ถือว่า "อ่านป้ายไม่ชัด"
# (มักเกิดตอนฝนตก/แสงน้อย) → Exit Modal จะเตือนให้แคชเชียร์ตรวจทะเบียนจากรูปก่อน
LOW_CONFIDENCE_THRESHOLD = int(os.getenv("LOW_CONFIDENCE_THRESHOLD", "80"))


# ====================================================================
# Helper: โหลดกล้องที่ enabled จาก DB
# ====================================================================
def load_active_cameras() -> dict[str, dict]:
    """อ่านกล้องที่ enabled=True จาก DB คืน dict รูปแบบเดิม
    (เพื่อให้ services เก่าใช้ได้)"""
    from app.database import SessionLocal
    from app.models import CameraConfig

    with SessionLocal() as db:
        rows = db.query(CameraConfig).filter(CameraConfig.enabled == True).all()  # noqa: E712
        return {
            r.key: {
                "name": r.name,
                "ip": r.ip,
                "port": r.port,
                "username": r.username,
                "password": r.password,
                "model": r.model,
                "channel": r.channel,
                "barrier_gate_num": r.barrier_gate_num,
                "auto_open_allowed": r.auto_open_allowed,
                "detection_mode": getattr(r, "detection_mode", "pull") or "pull",
            }
            for r in rows
        }


def get_camera_cfg(key: str) -> dict | None:
    """ดึง config กล้องตัวเดียวจาก DB (ใช้ใน barrier control / snapshot)"""
    from app.database import SessionLocal
    from app.models import CameraConfig

    with SessionLocal() as db:
        r = db.query(CameraConfig).filter(CameraConfig.key == key).first()
        if not r:
            return None
        return {
            "key": r.key, "name": r.name, "ip": r.ip, "port": r.port,
            "username": r.username, "password": r.password,
            "model": r.model, "channel": r.channel,
            "barrier_gate_num": r.barrier_gate_num,
            "enabled": r.enabled,
            "auto_open_allowed": r.auto_open_allowed,
            "detection_mode": getattr(r, "detection_mode", "pull") or "pull",
            "rtsp_url": getattr(r, "rtsp_url", None),
        }
