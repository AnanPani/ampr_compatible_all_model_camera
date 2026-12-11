"""
FastAPI entrypoint — ANPR Multi-Vendor (Dahua / Excelsoo / Hikvision)
=====================================================================
ระบบเดียวรองรับกล้องอ่านป้าย 3 ยี่ห้อ — เลือกยี่ห้อได้จากหน้า Settings (admin) โดยไม่ต้อง
แก้โค้ด/รีสตาร์ท: ดู app/services/camera_vendor.py

router ของทั้ง 3 ยี่ห้อถูก mount ไว้พร้อมกัน (path ต่างกันอยู่แล้ว) แต่ handler ของแต่ละ
ยี่ห้อจะตรวจก่อนว่า "ยี่ห้อที่เลือกอยู่" ตรงกับตัวเองไหม — ถ้าไม่ตรงจะตอบ 200 เปล่า ๆ
(ไม่ประมวลผล) เพื่อกันกล้องตัวเก่าที่ยังตั้งค่าไว้ยิงเข้ามาปนหลังสลับยี่ห้อ
"""
import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.database import init_db
from app.routers import auth as auth_router
from app.routers import archive
from app.routers import (
    cameras, cashier, dahua_push, dashboard, equipment, events, excelsoo_push,
    hikvision_push, maintenance, members, parking, payments, plates, push_probe,
    settings, stamps, ws,
)
from app.services import camera_vendor
from app.services.listener_manager import listener_manager

# Windows ที่ locale ไม่ใช่ UTF-8 (หรือรันแบบ redirect log ไปไฟล์/service) จะพิมพ์ข้อความ
# ไทยใน log ไม่ได้ → บังคับ stdout/stderr เป็น UTF-8 แบบแทนอักขระที่ encode ไม่ได้
# (ต้องทำก่อน logging.basicConfig และก่อนมี log ใด ๆ)
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent

# รอบ sync ทะเบียน VIP/Member (ที่จ่ายแล้ว) ขึ้นไปเก็บในตัวกล้อง — ให้กล้องเปิดไม้กั้นได้เอง
# ทันทีโดยไม่ต้องรอ round-trip มาหา server (วิธียืนยัน/ข้อจำกัดขึ้นกับยี่ห้อ ดู
# app/services/camera_vendor.py + *_trust_list.py ของแต่ละยี่ห้อ)
TRUST_LIST_SYNC_INTERVAL_SEC = 15 * 60

# หน่วงงานเบื้องหลังรอบแรกหลัง start — ให้ uvicorn bind พอร์ตเสร็จก่อน
# ถ้าเปิดไม่ขึ้น (พอร์ตชน/ถูกบล็อก) งานเหล่านี้จะยังไม่เริ่มยิงกล้อง → ปิดได้สะอาด
# และ log จะไม่เต็มไปด้วย error ของกล้องที่ยังไม่พร้อม
STARTUP_DELAY_SEC = 20


def _log_push_targets() -> None:
    """พิมพ์ URL ที่กล้องแต่ละตัวต้องยิงเข้ามา + ปรับ 'ที่อยู่ Server' ให้ตรงพอร์ตที่รันจริง

    ทำไมต้องปรับ: ถ้า launcher ต้องเปลี่ยนพอร์ต (8000 ถูกบล็อก → 8008) แต่ค่า server_port
    เดิมใน DB ยังเป็น 8000 หน้า Settings จะสร้าง Push URL ผิด ทำให้กล้องยิงไปผิดพอร์ต
    แล้วระบบจะ "ไม่มีทะเบียนเข้ามา" ทั้งที่ทุกอย่างดูปกติ
    """
    from app.database import SessionLocal
    from app.models import CameraConfig, SystemSetting
    from app.services import camera_vendor

    runtime_port = (os.getenv("ANPR_RUNTIME_PORT") or "").strip()
    try:
        with SessionLocal() as db:
            def _get(key: str) -> str:
                row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
                return (row.value if row and row.value else "") or ""

            def _set(key: str, value: str) -> None:
                row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
                if row:
                    row.value = value
                else:
                    db.add(SystemSetting(key=key, value=value))

            if runtime_port:
                stored = _get("server_port")
                if stored != runtime_port:
                    _set("server_port", runtime_port)
                    db.commit()
                    logger.warning(
                        "'ที่อยู่ Server' ถูกปรับเป็นพอร์ต %s ตามที่รันจริง (เดิม %s) — "
                        "อย่าลืมตั้ง Push URL ในหน้าเว็บกล้องให้ตรงพอร์ตนี้ด้วย",
                        runtime_port, stored or "ยังไม่ตั้ง",
                    )

            server_ip = _get("server_ip") or camera_vendor.lan_ip()
            port = runtime_port or _get("server_port") or "8000"
            base = f"http://{server_ip}:{port}"
            vendor = camera_vendor.current_vendor()
            label = camera_vendor.vendor_info()["label"]
            cams = db.query(CameraConfig).order_by(CameraConfig.key).all()

            if not _get("camera_vendor"):
                logger.warning(
                    "ยังไม่ได้เลือกยี่ห้อกล้องใน Settings — กำลังใช้ค่าเริ่มต้น '%s'. "
                    "ถ้ากล้องหน้างานเป็นยี่ห้ออื่น ต้องไปเปลี่ยนที่ Settings → 🧩 ชุดอุปกรณ์ "
                    "ก่อน ไม่งั้น event จากกล้องจะถูกปฏิเสธ (404) และจะไม่มีทะเบียนเข้ามา",
                    vendor,
                )

            logger.info("-" * 72)
            logger.info("ยี่ห้อกล้องที่ใช้งาน: %s (%s)", vendor, label)
            logger.info("กล้องต้องยิง event (Push) มาที่: %s", base)
            for cam in cams:
                push_url = camera_vendor.push_info(cam.key, base)["url"]
                logger.info("   %-9s %-15s %s  %s", cam.key, cam.ip, push_url,
                            "" if cam.enabled else "(ปิดใช้งาน)")
            logger.info("ถ้าไม่มีทะเบียนเข้ามา ให้ตรวจ: (1) Model ตรวจจับในหน้า Settings "
                        "(2) URL/Port ที่ตั้งในหน้าเว็บกล้อง (3) Windows Firewall อนุญาต "
                        "inbound TCP %s", port)
            logger.info("-" * 72)
    except Exception as e:  # noqa: BLE001
        logger.warning("ตรวจสอบ push target ไม่สำเร็จ: %s", e)


async def _trust_list_sync_loop():
    """รัน sync เป็นระยะ ในเธรดพื้นหลัง (run_in_executor) — งานนี้เป็น blocking I/O ล้วน
    (query DB + ยิง HTTP/ISAPI/CGI หากล้องหลายตัว) กันไม่ให้บล็อก event loop หลักตอน sync
    ยี่ห้อที่ใช้อยู่ถูกเลือกใหม่ทุกรอบ (admin สลับยี่ห้อได้โดยไม่ต้องรีสตาร์ท server)
    """
    from app.database import SessionLocal

    loop = asyncio.get_running_loop()

    def _run_once():
        with SessionLocal() as db:
            return camera_vendor.sync_all(db)

    await asyncio.sleep(STARTUP_DELAY_SEC)   # ให้ server พร้อมก่อน (ดูคอมเมนต์ด้านบน)
    while True:
        try:
            await loop.run_in_executor(None, _run_once)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.error("Trust-list sync loop failed: %s", e)
        await asyncio.sleep(TRUST_LIST_SYNC_INTERVAL_SEC)


async def _led_watchdog_loop():
    """Loop ยิงข้อความ Idle ทับป้าย LED ทุกกล้องซ้ำทุก LED_WATCHDOG_INTERVAL_SEC วิ
    (แบบไม่มีเงื่อนไข — เว้นเฉพาะกล้องที่เพิ่งโชว์ข้อความรถภายใน REVERT_TO_IDLE_SEC วิ)
    จอจึงกลับ Idle เสมอไม่ว่าก่อนหน้าจะพลาดอะไรมา — ดู hikvision_led.py::led_watchdog_tick

    ป้าย LED มีเฉพาะกล้อง Hikvision — ถ้ายี่ห้อที่เลือกอยู่ไม่ใช่ Hikvision จะข้ามรอบนั้น
    (ยังวนอยู่เพื่อให้สลับยี่ห้อกลับมาแล้วทำงานต่อได้ทันทีโดยไม่ต้องรีสตาร์ท)
    """
    from app.services.hikvision_led import LED_WATCHDOG_INTERVAL_SEC, led_watchdog_tick

    logger.info("LED idle re-assert loop started (ทุก %ss) — ทำงานเฉพาะตอนยี่ห้อที่เลือก"
                " เป็น Hikvision", LED_WATCHDOG_INTERVAL_SEC)
    loop = asyncio.get_running_loop()
    await asyncio.sleep(LED_WATCHDOG_INTERVAL_SEC)   # ให้ server พร้อมก่อน (เหมือน trust-list)
    while True:
        try:
            if camera_vendor.current_vendor() == camera_vendor.VENDOR_HIKVISION:
                await loop.run_in_executor(None, led_watchdog_tick)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.error("LED watchdog loop failed: %s", e)
        await asyncio.sleep(LED_WATCHDOG_INTERVAL_SEC)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Initializing database...")
    init_db()
    _log_push_targets()
    logger.info("Camera vendor: %s", camera_vendor.current_vendor())
    logger.info("Starting ANPR listeners...")
    loop = asyncio.get_running_loop()
    listener_manager.attach_loop(loop)
    listener_manager.start_all()
    sync_task = asyncio.create_task(_trust_list_sync_loop())
    led_watchdog_task = asyncio.create_task(_led_watchdog_loop())
    yield
    sync_task.cancel()
    led_watchdog_task.cancel()
    logger.info("Shutting down")


app = FastAPI(
    title="ANPR System (Multi-Vendor)",
    description="ระบบจัดการกล้องอ่านป้ายทะเบียน — รองรับ Dahua ITC (ITSAPI), "
                "Excelsoo X83E (Open API Mode 5) และ Hikvision DS-TMC200-E1 (ISAPI) "
                "เลือกยี่ห้อได้จากหน้า Settings",
    version="2.1.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")

# routers
app.include_router(auth_router.router)
app.include_router(cameras.router)
app.include_router(events.router)
app.include_router(plates.router)
app.include_router(ws.router)
# push (webhook) ของทั้ง 3 ยี่ห้อ — แต่ละตัวตรวจ "ยี่ห้อที่เลือกอยู่" เองก่อนประมวลผล
app.include_router(dahua_push.router)       # /NotificationInfo/*
app.include_router(excelsoo_push.router)    # /excelsoo/push
app.include_router(hikvision_push.router)   # /hikvision/event[/<camera_key>]
# GET probe ของ endpoint เหล่านั้น (ไว้เปิดในเบราว์เซอร์ตรวจหน้างาน — ไม่บันทึกอะไร)
app.include_router(push_probe.router)
app.include_router(parking.router)
app.include_router(settings.router)
app.include_router(cashier.router)
app.include_router(dashboard.router)
app.include_router(members.router)
app.include_router(stamps.router)
app.include_router(payments.router)
app.include_router(equipment.router)
app.include_router(maintenance.router)
app.include_router(archive.router)


# ====================================================================
# Page routes — ส่งหน้า HTML, ตรวจ token ฝั่ง JS ผ่าน /api/auth/me
# (ไม่บังคับ auth ที่ FastAPI เพราะ JS จะ redirect ไป /login เอง)
# ====================================================================
@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request=request, name="index.html", context={})


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="login.html", context={})


@app.get("/admin", response_class=HTMLResponse)
def admin_login_page(request: Request):
    """หน้า login เฉพาะผู้ดูแลระบบ (admin) — แยกจากหน้าพนักงาน"""
    return templates.TemplateResponse(request=request, name="admin_login.html", context={})


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    return templates.TemplateResponse(request=request, name="settings.html", context={})


@app.get("/healthz")
def healthz():
    return {"status": "ok", "vendor": camera_vendor.current_vendor()}


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """เบราว์เซอร์ขอ favicon อัตโนมัติ — ตอบ 204 ไปเลย ไม่ปล่อยให้ไปตกที่ catch-all
    ของ Excelsoo (ที่รับเฉพาะ POST) แล้วกลายเป็น 405 รบกวน console ของหน้าเว็บ"""
    return Response(status_code=204)


# ====================================================================
# Excelsoo Mode 5 — catch-all (ต้อง register "ท้ายสุด")
# กล้อง Excelsoo ตั้ง Path ในหน้า config เป็นอะไรก็ได้ (เช่น /, /postdir, /ais) ตัวนี้รับ
# POST ที่ "ไม่ตรง route อื่นใด" แล้วเช็คว่าเป็น Excelsoo จริงก่อนค่อยประมวลผล (ไม่งั้น 404)
# วิธีแนะนำยังคงเป็น Path = /excelsoo/push แต่ตัวนี้ช่วยให้ตั้ง path อื่นก็ยังรับได้
# (handler ยังตรวจ "ยี่ห้อที่เลือกอยู่" เองอีกชั้น — ถ้าไม่ใช่ Excelsoo จะตอบ ack เปล่า)
# ====================================================================
from app.routers.excelsoo_push import excelsoo_catch_all  # noqa: E402

app.add_api_route(
    "/{full_path:path}", excelsoo_catch_all, methods=["POST"], include_in_schema=False,
)
