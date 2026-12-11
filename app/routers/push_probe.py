"""
Push-endpoint probes (GET only)
===============================
เปิด URL ของ endpoint รับ push ในเบราว์เซอร์แล้วเห็นสถานะได้ทันที — ใช้ตรวจหน้างานว่า
"พอร์ตเปิดไหม / เส้นทางถูกไหม / ยี่ห้อที่เลือกตรงกับกล้องไหม" โดยไม่ต้องมี token

ตัวรับ event จริงยังเป็น POST เหมือนเดิม (กล้องเป็นคนส่ง) — GET เหล่านี้:
  - ไม่บันทึก event / ไม่เปิดไม้กั้น / ไม่มีผลข้างเคียงใด ๆ
  - ตอบ JSON บอกว่ายี่ห้อที่ระบบเลือกอยู่คืออะไร และ endpoint นี้ใช้กับยี่ห้อไหน

ถ้าเปิดด้วย GET แล้วได้ 405 แบบเดิม แปลว่าไฟล์นี้ยังไม่ถูก mount (เวอร์ชันเก่า)
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from app.services import camera_vendor

router = APIRouter(tags=["push-probe"], include_in_schema=False)

# path จริง (ตัวพิมพ์ต้องตรงกับที่ลงทะเบียน) -> (vendor key, ชื่อที่ใช้แสดง)
_ENDPOINTS: dict[str, tuple[str, str]] = {
    "/NotificationInfo/TollgateInfo": (camera_vendor.VENDOR_DAHUA, "Dahua ITC (ITSAPI)"),
    "/excelsoo/push": (camera_vendor.VENDOR_EXCELSOO, "Excelsoo X83E (Open API Mode 5)"),
    "/hikvision/event": (camera_vendor.VENDOR_HIKVISION, "Hikvision DS-TMC200-E1 (ISAPI)"),
}


def _probe(path: str) -> dict:
    expected, label = _ENDPOINTS.get(path, ("?", "?"))
    active = camera_vendor.current_vendor()
    match = active == expected
    if match:
        hint = f"✅ ยี่ห้อตรงกัน — กล้อง {label} ยิง POST เข้ามาที่นี่ได้เลย"
    else:
        hint = (f"⚠ ยี่ห้อที่ระบบเลือกอยู่คือ '{active}' แต่ endpoint นี้ใช้กับ {label} — "
                f"ถ้ากล้องหน้างานเป็น {label} ให้ไปเปลี่ยนที่หน้า Settings → 🧩 ชุดอุปกรณ์ "
                "(ถ้าไม่ตรง กล้องจะถูกตอบ 404 และจะไม่มีทะเบียนเข้ามา)")
    return {
        "endpoint": path,
        "accepted_method": "POST",
        "note": ("นี่คือ endpoint รับ push จากกล้อง (POST เท่านั้น) — "
                 "การเปิดด้วยเบราว์เซอร์ (GET) จะได้ข้อความนี้ ไม่ใช่ error"),
        "expected_vendor_for_this_endpoint": expected,
        "expected_label": label,
        "active_vendor": active,
        "active_label": camera_vendor.vendor_info()["label"],
        "match": match,
        "hint": hint,
    }


def _make_probe(path: str):
    def _handler() -> dict:  # noqa: D401
        return _probe(path)

    return _handler


# ลงทะเบียน GET ไว้ทุก endpoint ที่กล้องใช้ POST (ไม่ผูก dependency เรื่องยี่ห้อ
# เพื่อให้ตรวจได้เสมอ ถึงแม้ยี่ห้อจะยังตั้งไม่ตรง)
for _path in _ENDPOINTS:
    router.add_api_route(_path, _make_probe(_path), methods=["GET"], include_in_schema=False)


@router.get("/push-check", include_in_schema=False)
def push_check(request: Request):
    """สรุปทุก endpoint + ยี่ห้อที่เลือกอยู่ (เปิดในเบราว์เซอร์ได้)"""
    return {
        "active_vendor": camera_vendor.current_vendor(),
        "active_label": camera_vendor.vendor_info()["label"],
        "endpoints": {p: _probe(p) for p in _ENDPOINTS},
        "hint": ("กล้องต้องยิง POST มาที่ endpoint ของยี่ห้อที่เลือก — "
                 "ถ้าไม่แน่ใจให้เปิดดูที่หน้า Settings → 📡 ตรวจสอบการรับ event (Push)"),
    }
