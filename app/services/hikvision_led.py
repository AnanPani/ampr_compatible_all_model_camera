"""
Hikvision LED sign control — DS-TMC200-E1 ป้าย LED ในตัวกล้อง
==================================================================
ยืนยันกับกล้องจริงแล้ว (probe_led.py / probe_led2.py) ว่าจอ LED ที่ต่อพ่วงอยู่ฟังคำสั่งจาก
"Multi-Scene LED" API ไม่ใช่ endpoint พื้นฐาน LEDConfiguration ตัวเดียว (ตัวนั้นเขียนสำเร็จ
แต่จอไม่แสดงผล เพราะกล้องรุ่นนี้เปิด isSupportLEDConfigurationsMultiScene ไว้):

  GET/PUT /ISAPI/Parking/channels/<channelID>/LEDConfigurations/multiScene/<SID>?format=json

กล้องมี 3 scene slot จริง (SID 4 ตอบ "Device Error"):
  SID 1 = mode:"passingVehicle", passingVehicleType:"temporaryVehicle"  — ป้ายไม่อยู่ใน
          whitelist ในตัวกล้อง (VCL) — ครอบคลุม visitor/blocked/overdue ทั้งหมด (กล้องแยก
          ไม่ออกว่า "ไม่อยู่ใน VCL" เพราะ visitor หรือเพราะถูกบล็อก)
  SID 2 = mode:"noVehicle"   — ไม่มีรถ (idle)
  SID 3 = mode:"passingVehicle", passingVehicleType:"fixedVehicle" — ป้ายอยู่ใน VCL
          whitelist ในตัวกล้องแล้ว (ตรงกับ VIP + Member ที่จ่ายแล้ว — ดู
          hikvision_trust_list.py::eligible_plates ซึ่ง sync ทะเบียนกลุ่มนี้ลง VCL อยู่แล้ว)

กล้องแต่ละตัวตั้ง ctrlMode="platform" ไว้แล้ว (พบตอน probe) แปลว่า "เรา" (server) เป็นคนสั่ง
เนื้อหาที่แสดงเองทั้งหมด กล้องจะไม่สลับเนื้อหาอัตโนมัติจาก allow/block list ของมันเอง — สลับแค่
"scene ไหน active" (1/2/3) เองตามที่เห็นรถ+เช็คว่าป้ายอยู่ใน VCL ไหม แต่เนื้อหาที่โชว์ในแต่ละ
scene เป็นค่าที่เรา PUT ไว้ล่วงหน้า

แต่ละ scene มี 2 บรรทัดจริง (จอ 2 แถวพร้อมกัน ไม่ใช่สลับหน้า):
  ShowInfo id=1 = บรรทัดบน (ทักทาย) — คุมผ่าน field "text"
  ShowInfo id=2 = บรรทัดล่าง — ผู้ติดตั้งเดิมตั้งเป็นวันที่+เวลา ("YYYY-MM-DD"/"hh-mm-ss")
                  ถ้าตั้ง field "text2" จะเขียนทับเป็นข้อความ custom แทนวันที่-เวลา
                  **สำคัญ**: sid 1/3 (passingVehicle) กล้องเขียน customValue=ทะเบียนรถที่อ่านได้
                  ลงบรรทัดนี้เองอัตโนมัติทุกครั้งที่มีรถผ่าน (ยืนยันจาก probe_led3.py) โดยไม่ผ่าน
                  เราเลย — ถ้าไม่ตั้ง text2 ตอน "idle" (led_watchdog_tick/push_scene("idle")) โค้ด
                  จะรีเซ็ตบรรทัดนี้กลับเป็นวันที่-เวลาอัตโนมัติให้เอง (_reset_show_info_datetime)
                  ไม่งั้นทะเบียนคันล่าสุดจะค้างวนอยู่ตลอดแม้บรรทัดบนจะกลับเป็น Idle ถูกต้องแล้ว

ข้อจำกัดสำคัญที่ต้องรู้:
  - กล้องแยกไม่ออกระหว่าง VIP กับ Member (ทั้งคู่ = "fixedVehicle" ถ้าอยู่ใน VCL) และแยกไม่ออก
    ระหว่าง Visitor กับ Blocked (ทั้งคู่ = "temporaryVehicle" ถ้าไม่อยู่ใน VCL) — ข้อความ
    จึงเป็น "ต่อกลุ่ม" ไม่ใช่ "ต่อคน/ทะเบียน" แบบที่ตั้งใจไว้ตอนแรก (mockup ที่นำเสนอลูกค้า)
  - exit_fee (ค่าจอดที่คิดเงินจริง) รู้ผลหลังแคชเชียร์กดเก็บเงิน ซึ่งอาจช้ากว่าจังหวะที่กล้อง
    detect รถผ่าน — อาจโชว์ไม่ทันรถคันที่เพิ่งจ่าย (จะไปโชว์ให้คันถัดไปแทน) เป็นข้อจำกัดของ
    สถาปัตยกรรม scene-based ของกล้อง ไม่ใช่บั๊ก
"""
from __future__ import annotations

import json
import logging
import threading
import time

import requests
from requests.auth import HTTPDigestAuth

logger = logging.getLogger(__name__)

_TIMEOUT = 6

# scene ภายในระบบเรา (ตั้งข้อความแยกได้ในหน้า Settings) -> sid ของกล้อง
# ยุบเหลือ 3 "กลุ่ม" ตรงกับ state จริงที่กล้องรองรับพอดี (registered/temporary/idle) แล้วแยกแต่ละ
# กลุ่มตาม "ทิศทาง" (_in/_out) อีกชั้น เพราะกล้องขาเข้ากับขาออกเป็นคนละตัว/คนละจอกันจริง ๆ
# (car_entry vs car_exit, mc_entry vs mc_exit) แต่ led_config เป็น config กลางอันเดียว ถ้าไม่แยก
# ทิศทาง ข้อความที่ตั้งไว้จะไปโผล่เหมือนกันทั้งจอเข้าและจอออก (เช่น จอออกจะพูด "ยินดีต้อนรับ"
# แทนที่จะพูด "ขอบคุณ" หรือบอกยอดค่าจอด) — ดู push_scene()/led_watchdog_tick() ที่เลือก sub-scene
# ตามทิศทางของกล้องนั้น ๆ (CAMERA_DIRECTION) ให้อัตโนมัติ
#   registered_in / registered_out = sid 3 (passingVehicleType:"fixedVehicle") — ทะเบียนรู้จักแล้ว
#   temporary_in / temporary_out   = sid 1 (passingVehicleType:"temporaryVehicle") — ไม่รู้จัก/ไม่อยู่ VCL
#   idle_in / idle_out = sid 2 (mode:"noVehicle") — ไม่มีรถ — ต่างจาก 2 กลุ่มบนตรงที่ "ไม่มี event
#   ANPR ให้ trigger" (ไม่มีรถ = กล้องไม่ส่ง push อะไรมาเลย) จึงต้องยิงตอนบันทึกค่าใน Settings
#   โดยตรง ไม่ใช่ยิงจาก anpr_listener.py/cashier.py แบบ 2 กลุ่มบน — ดู push_idle_to_all_cameras()
SCENES = ("registered_in", "registered_out", "temporary_in", "temporary_out", "idle_in", "idle_out")
SCENE_TO_SID = {
    "registered_in": 3, "registered_out": 3,
    "temporary_in": 1, "temporary_out": 1,
    "idle_in": 2, "idle_out": 2,
}

# text2 ปล่อยว่างไว้เป็นดีฟอลต์ทุก scene = ไม่แตะบรรทัดล่าง (คงวันที่-เวลาเดิมที่ผู้ติดตั้งตั้งไว้)
DEFAULT_LED_CONFIG = {
    "enabled": True,
    "scenes": {
        "registered_in":  {"enabled": True, "text": "ยินดีต้อนรับ", "text2": ""},
        "registered_out": {"enabled": True, "text": "ขอบคุณค่ะ เดินทางปลอดภัย", "text2": ""},
        "temporary_in":   {"enabled": True, "text": "รอเจ้าหน้าที่ตรวจ", "text2": ""},
        "temporary_out":  {"enabled": True, "text": "ค่าจอด {fee} บาท", "text2": "จอด {duration}"},
        "idle_in":        {"enabled": True, "text": "ยินดีต้อนรับ", "text2": ""},
        "idle_out":       {"enabled": True, "text": "SKHOME WELCOME", "text2": ""},
    },
}


def load_led_config(db) -> dict:
    """อ่าน led_config จาก DB (คืนดีฟอลต์ถ้ายังไม่ตั้ง) — merge กับดีฟอลต์กัน key หาย
    ตอนเพิ่ม scene ใหม่ในโค้ดแล้ว config เก่าใน DB ยังไม่มี key นั้น
    """
    from app.models import SystemSetting

    row = db.query(SystemSetting).filter(SystemSetting.key == "led_config").first()
    if not row or not row.value:
        return json.loads(json.dumps(DEFAULT_LED_CONFIG))  # deep copy
    try:
        cfg = json.loads(row.value)
    except (ValueError, TypeError):
        return json.loads(json.dumps(DEFAULT_LED_CONFIG))

    merged = json.loads(json.dumps(DEFAULT_LED_CONFIG))
    merged["enabled"] = bool(cfg.get("enabled", merged["enabled"]))
    scenes_in = cfg.get("scenes") or {}
    for scene in SCENES:
        if scene in scenes_in and isinstance(scenes_in[scene], dict):
            merged["scenes"][scene].update(scenes_in[scene])
    return merged


def render_text(template: str, ctx: dict) -> str:
    """เติม placeholder แบบไม่พังถ้า key หาย (ต่างจาก str.format ที่ raise KeyError)"""
    class _Safe(dict):
        def __missing__(self, key):
            return ""
    try:
        return template.format_map(_Safe(**ctx))
    except Exception:  # noqa: BLE001 — template พังจากค่าที่ผู้ใช้พิมพ์เอง ไม่ควรทำ event ล้ม
        return template


def _base_url(cfg: dict) -> str:
    return f"http://{cfg['ip']}:{cfg['port']}"


def _auth(cfg: dict) -> HTTPDigestAuth:
    return HTTPDigestAuth(cfg["username"], cfg["password"])


def _multiscene_url(cfg: dict, channel: int, sid: int) -> str:
    return f"{_base_url(cfg)}/ISAPI/Parking/channels/{channel}/LEDConfigurations/multiScene/{sid}"


def get_multiscene(cfg: dict, channel: int = 1, sid: int = 1) -> dict | None:
    """GET scene ปัจจุบัน — คืน None ถ้าอ่านไม่ได้ (กล้องปิด/ไม่รองรับ/sid ไม่มีจริง)"""
    try:
        r = requests.get(f"{_multiscene_url(cfg, channel, sid)}?format=json",
                         auth=_auth(cfg), timeout=_TIMEOUT)
        if r.status_code < 400:
            return r.json()
        logger.debug("[led] %s GET scene %d failed: HTTP %s", cfg.get("ip"), sid, r.status_code)
    except Exception as e:  # noqa: BLE001
        logger.debug("[led] %s GET scene %d failed: %s", cfg.get("ip"), sid, e)
    return None


def get_led_capabilities(cfg: dict, channel: int = 1) -> dict:
    """GET multiScene capabilities — ใช้ตอนกด "ทดสอบ" ในหน้า settings เพื่อยืนยันว่ากล้อง
    รุ่น/เฟิร์มแวร์นี้ยังรองรับ Multi-Scene LED เหมือนที่ probe ไว้ก่อนหน้า
    """
    try:
        r = requests.get(
            f"{_base_url(cfg)}/ISAPI/Parking/channels/{channel}/LEDConfigurations/multiScene/capabilities?format=json",
            auth=_auth(cfg), timeout=_TIMEOUT,
        )
        return {"ok": r.status_code < 400, "status_code": r.status_code, "body": r.text[:2000]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "status_code": None, "body": str(e)}


def _set_show_info_text(scene: dict, show_info_id: int, message: str) -> bool:
    """แทนที่ LineInfoList ทั้งหมดของ ShowInfo (แถวจอ) นี้ด้วยข้อความ custom แถวเดียว
    (ใช้ทั้งบรรทัดบน id=1 และบรรทัดล่าง id=2 — บรรทัดล่างเดิมมี 2 LineInfo คือวันที่+เวลา
    ถ้าสั่งแทนที่จะรวมเหลือ 1 ข้อความ custom แทน) คืน True ถ้าเจอ ShowInfo นั้นจริง
    """
    for led_wrap in scene.get("LEDConfigurationList", []):
        led = led_wrap.get("LEDConfiguration", {})
        for show_wrap in led.get("ShowInfoList", []):
            info = show_wrap.get("ShowInfo", {})
            if info.get("id") != show_info_id:
                continue
            info["LineInfoList"] = [{"LineInfo": {"id": 1, "customValue": message}}]
            return True
    return False


def _reset_show_info_datetime(scene: dict, show_info_id: int) -> bool:
    """รีเซ็ต ShowInfo (แถวจอ) นี้กลับเป็น "วันที่/เวลาอัตโนมัติ" ของกล้อง (LineInfo.value =
    "YYYY-MM-DD"/"hh-mm-ss" แทน customValue) — เหมือนค่าที่ scene 2 (noVehicle) ใช้อยู่แต่แรก

    ทำไมต้องมี: กล้องเขียน customValue=ทะเบียนที่อ่านได้ ลง ShowInfo id=2 (บรรทัดล่าง) ของ
    sid 1/3 เองอัตโนมัติทุกครั้งที่มีรถผ่าน (ยืนยันจาก probe_led3.py — LineInfoList capabilities
    มี value option "plate" และ readback หลังรถผ่านจริงเจอ customValue เป็นเลขทะเบียนจริง) โดยที่
    เราไม่เคยสั่งเลย และไม่เกี่ยวกับ ctrlMode=platform (field นั้นคุมแค่เนื้อหาที่เรา custom เอง)
    ถ้า watchdog กลับไป idle แล้วไม่รีเซ็ตบรรทัดนี้ด้วย จะค้างโชว์ทะเบียนคันล่าสุดวนไปเรื่อยๆ
    ต่อให้บรรทัดบนกลับเป็นข้อความ Idle ถูกต้องแล้วก็ตาม
    """
    for led_wrap in scene.get("LEDConfigurationList", []):
        led = led_wrap.get("LEDConfiguration", {})
        for show_wrap in led.get("ShowInfoList", []):
            info = show_wrap.get("ShowInfo", {})
            if info.get("id") != show_info_id:
                continue
            info["LineInfoList"] = [
                {"LineInfo": {"id": 1, "value": "YYYY-MM-DD"}},
                {"LineInfo": {"id": 2, "value": "hh-mm-ss"}},
            ]
            return True
    return False


def set_multiscene_text(cfg: dict, message: str, *, channel: int = 1, sid: int = 1,
                         message2: str | None = None, reset_line2_datetime: bool = False) -> dict:
    """แก้ข้อความบรรทัดบน (ShowInfo id=1) เสมอ — ถ้าส่ง message2 มาด้วย (ไม่ใช่ None/ว่าง)
    จะแก้บรรทัดล่าง (ShowInfo id=2) เป็นข้อความ custom นั้น ถ้า reset_line2_datetime=True (และ
    ไม่ได้ส่ง message2) จะรีเซ็ตบรรทัดล่างกลับเป็นวันที่-เวลาอัตโนมัติแทน (ล้างทะเบียนที่กล้อง
    เขียนค้างไว้เอง — ดู _reset_show_info_datetime) ไม่งั้นปล่อยบรรทัดล่างไว้เฉยๆ ตามเดิม
    อ่าน config เดิมมาก่อนแล้วแก้เฉพาะบรรทัดที่สั่ง (read-modify-write) เพื่อคงค่าที่ผู้ติดตั้ง
    ตั้งไว้แล้ว (brightness, fontColor, ฯลฯ) ไม่ให้หายไปตอนเราเขียนทับ
    """
    message = (message or "")[:40]
    current = get_multiscene(cfg, channel, sid)
    if not current or "SingleSceneLEDConfigurations" not in current:
        return {"ok": False, "status_code": None,
                "body": f"อ่าน config เดิมของ scene {sid} ไม่ได้ (GET ล้มเหลว หรือ scene นี้ไม่มีจริง)"}

    scene = current["SingleSceneLEDConfigurations"]
    updated = _set_show_info_text(scene, 1, message)
    if message2:
        updated = _set_show_info_text(scene, 2, message2[:40]) or updated
    elif reset_line2_datetime:
        updated = _reset_show_info_datetime(scene, 2) or updated
    if not updated:
        return {"ok": False, "status_code": None,
                "body": f"ไม่พบ ShowInfo ที่จะแก้ในโครงสร้าง config ของ scene {sid} "
                        f"— โครงสร้างจริงของกล้องนี้อาจต่างจากที่ probe ไว้ก่อนหน้า"}

    try:
        r = requests.put(
            f"{_multiscene_url(cfg, channel, sid)}?format=json",
            json=current, auth=_auth(cfg), timeout=_TIMEOUT,
        )
        ok = r.status_code < 400
        if not ok:
            logger.warning("[led] %s set scene %d text failed: HTTP %s %s",
                           cfg.get("ip"), sid, r.status_code, r.text[:200])
        return {"ok": ok, "status_code": r.status_code, "body": r.text[:800]}
    except Exception as e:  # noqa: BLE001
        logger.warning("[led] %s set scene %d text failed: %s", cfg.get("ip"), sid, e)
        return {"ok": False, "status_code": None, "body": str(e)}


# หลังโชว์ข้อความรถเข้า/ออกแล้ว กี่วินาทีถึงเคลียร์กลับเป็นข้อความ Idle — กันจอค้างข้อมูล
# ของคันล่าสุดไว้เรื่อยๆ (กล้องไม่ได้สลับ scene กลับ noVehicle ให้เองตรงเวลาที่คาดไว้ ต่อให้ตั้ง
# displayTime ในตัวกล้องไว้ก็ตาม — เคลียร์เองจากฝั่ง server ชัวร์กว่า)
REVERT_TO_IDLE_SEC = 30

# รอบ loop ยิงข้อความ Idle ซ้ำ (ดู led_watchdog_tick)
LED_WATCHDOG_INTERVAL_SEC = 10

# ---- state กลาง: เวลา (monotonic) ที่ (ip, sid) นี้เพิ่งโชว์ข้อความรถเข้า/ออกล่าสุด ----
# แนวทางปัจจุบัน = "loop ยิง Idle ซ้ำแบบไม่มีเงื่อนไข" (opt-out): led_watchdog_tick เขียน
# ข้อความ Idle ทับ sid 1 และ 3 ของทุกกล้องทุกรอบ ยกเว้น (ip, sid) ที่เพิ่งโชว์ข้อความรถไปไม่ถึง
# REVERT_TO_IDLE_SEC วิ (ให้ข้อความโชว์ครบเวลาก่อน) — ต่างจาก 2 แบบก่อนหน้าที่พังมาแล้วจริง:
#   v1: spawn thread + sleep(10) + ยิง HTTP ครั้งเดียว — call เดียวพลาด = ค้างถาวร ไม่มี retry
#   v2: watchdog แบบ opt-in (revert เฉพาะที่ "ลงทะเบียน" ไว้) — ถ้าลงทะเบียนพลาด/state หาย
#       ตอน restart/deploy ไม่ครบ = ไม่มีอะไรให้ revert จอค้างเงียบๆ เหมือนไม่ได้แก้
# แบบ opt-out นี้ converge กลับ Idle เสมอไม่ว่าจะพังจากอะไร เพราะไม่พึ่ง state ใดๆ ในการ "เริ่ม"
# ยิง — state มีไว้แค่ "ยั้ง" ไม่ให้เขียนทับข้อความรถที่เพิ่งขึ้น และถึง state นี้หายไป ผลเสีย
# แค่ข้อความรถโดนเคลียร์เร็วไป 1 รอบ ไม่ใช่จอค้าง
_state_lock = threading.Lock()
_last_show_ts: dict[tuple[str, int], float] = {}   # (ip, sid) -> monotonic ของ push ล่าสุด


def push_scene(cfg: dict, scene: str, ctx: dict, led_config: dict | None = None) -> int | None:
    """ยิงข้อความ LED ของสถานการณ์นี้ไปกล้อง (แมป scene ภายในระบบเรา -> sid จริงของกล้อง
    ผ่าน SCENE_TO_SID) — ไม่ raise เพื่อไม่ให้ error ของ LED กระทบ flow หลัก (เปิดไม้กั้น/
    บันทึก event) ซึ่งสำคัญกว่ามาก คืน sid ที่ยิง "สำเร็จจริง" เท่านั้น (None ถ้าปิดใช้งาน/
    ข้อความว่าง/ยิงไม่สำเร็จ) — ใช้ต่อใน trigger_scene_async เพื่อลงทะเบียน watchdog
    """
    if led_config is None:
        from app.database import SessionLocal
        with SessionLocal() as db:
            led_config = load_led_config(db)

    if not led_config.get("enabled"):
        logger.debug("[led] push_scene(%s) skipped — led disabled ทั้งระบบ", scene)
        return None
    rule = (led_config.get("scenes") or {}).get(scene)
    if not rule or not rule.get("enabled"):
        logger.debug("[led] push_scene(%s) skipped — scene ปิดใช้งานอยู่", scene)
        return None

    text = render_text(rule.get("text") or "", ctx)
    if not text.strip():
        logger.debug("[led] push_scene(%s) skipped — ข้อความว่างหลัง render", scene)
        return None
    text2 = render_text(rule.get("text2") or "", ctx).strip() or None

    sid = SCENE_TO_SID.get(scene)
    if not sid:
        logger.warning("[led] unknown scene %s (ไม่มีใน SCENE_TO_SID)", scene)
        return None

    result = set_multiscene_text(cfg, text, sid=sid, message2=text2,
                                  reset_line2_datetime=(scene in ("idle_in", "idle_out") and text2 is None))
    if not result.get("ok"):
        logger.warning("[led] %s scene=%s sid=%d push FAILED: %s",
                       cfg.get("ip"), scene, sid, result.get("body"))
        return None
    logger.info("[led] %s scene=%s -> sid=%d text=%r text2=%r", cfg.get("ip"), scene, sid, text, text2)
    return sid


def _read_back_show_text(cfg: dict, channel: int, sid: int, show_info_id: int) -> str | None:
    """อ่าน config ของ scene กลับมาทันทีหลัง PUT เพื่อยืนยันว่ากล้อง "เก็บ" ค่าที่เราส่งไปจริง
    (แยกปัญหา "เขียนไม่เข้า" ออกจากปัญหา "เขียนเข้าแล้วแต่จอไม่ redraw ให้เห็น" — ถ้า readback
    ตรงกับที่เราสั่งแต่จอจริงยังค้าง แปลว่าไม่ใช่บั๊กโค้ดเราแล้ว เป็นพฤติกรรมจอ/กล้อง)
    """
    current = get_multiscene(cfg, channel, sid)
    if not current or "SingleSceneLEDConfigurations" not in current:
        return None
    scene = current["SingleSceneLEDConfigurations"]
    for led_wrap in scene.get("LEDConfigurationList", []):
        led = led_wrap.get("LEDConfiguration", {})
        for show_wrap in led.get("ShowInfoList", []):
            info = show_wrap.get("ShowInfo", {})
            if info.get("id") != show_info_id:
                continue
            lines = info.get("LineInfoList", [])
            if lines:
                return lines[0].get("LineInfo", {}).get("customValue")
    return None


def led_watchdog_tick() -> None:
    """เรียกเป็นระยะทุก LED_WATCHDOG_INTERVAL_SEC วิจาก background loop (main.py) —
    "loop ยิง Idle ซ้ำแบบไม่มีเงื่อนไข": เขียนข้อความ Idle ทับ sid 1 (visitor/blocked) และ
    sid 3 (VIP/Member) ของทุกกล้องที่ enabled ทุกรอบ ยกเว้น (ip, sid) ที่เพิ่งโชว์ข้อความรถ
    ไปไม่ถึง REVERT_TO_IDLE_SEC วิ (ให้ข้อความโชว์ครบเวลาก่อนค่อยโดนเคลียร์รอบถัดไป)

    ไม่พึ่ง state ในการเริ่มยิง — ยิงเสมอ จึง converge กลับ Idle ได้เองไม่ว่าก่อนหน้าจะพลาด
    อะไรมา (HTTP fail, restart, กล้อง latch scene ค้าง) และการยิงซ้ำตอนจอเป็น Idle อยู่แล้ว
    ก็แค่เขียนค่าเดิมทับค่าเดิม ไม่มีผลข้างเคียง — ยิงทีละตัว (ไม่ขนาน) กันกล้องโดน request ซ้อน

    Log ทุกจังหวะไว้ที่ระดับ INFO (ไม่ใช่ DEBUG เหมือนเดิม) เพราะ default log level ของแอพคือ
    INFO — เดิมยิง idle "สำเร็จ" ไม่มีบรรทัด log โผล่ในคอนโซลเลย (อยู่ระดับ DEBUG) ทำให้ดูจาก
    console ไม่ออกว่า loop นี้ทำงานจริงไหม หรือ "เว้น" (skip) เพราะเหตุผลอะไร
    """
    from app.config import CAMERA_DIRECTION
    from app.database import SessionLocal
    from app.models import CameraConfig

    try:
        with SessionLocal() as db:
            led_config = load_led_config(db)
            cameras = db.query(CameraConfig).filter(CameraConfig.enabled == True).all()  # noqa: E712
            cam_cfgs = [{"ip": c.ip, "port": c.port, "username": c.username, "password": c.password,
                         "direction": CAMERA_DIRECTION.get(c.key, "in")} for c in cameras]
    except Exception as e:  # noqa: BLE001
        logger.warning("[led] watchdog: โหลด config จาก DB ไม่ได้ (จะลองใหม่รอบหน้า): %s", e)
        return

    if not led_config.get("enabled"):
        logger.info("[led] watchdog tick: led_config.enabled=False — ข้ามทั้งหมด")
        return
    if not cam_cfgs:
        logger.info("[led] watchdog tick: ไม่มีกล้องที่ enabled ในระบบ — ไม่มีอะไรให้ทำ")
        return

    now = time.monotonic()
    for cfg in cam_cfgs:
        ip = cfg["ip"]
        idle_scene = "idle_out" if cfg["direction"] == "out" else "idle_in"
        idle_rule = (led_config.get("scenes") or {}).get(idle_scene) or {}
        if not idle_rule.get("enabled", True):
            logger.info("[led] watchdog: %s scene %s ปิดใช้งานอยู่ — ข้าม", ip, idle_scene)
            continue
        idle_text = render_text(idle_rule.get("text") or "", {})
        if not idle_text.strip():
            logger.info("[led] watchdog: %s ข้อความ %s ว่าง — ข้าม", ip, idle_scene)
            continue
        idle_text2 = render_text(idle_rule.get("text2") or "", {}).strip() or None

        for sid in (1, 3):
            with _state_lock:
                last = _last_show_ts.get((ip, sid))
            if last is not None and now - last < REVERT_TO_IDLE_SEC:
                logger.info("[led] watchdog: %s sid=%d skip re-assert — เพิ่งโชว์ข้อความรถไป "
                            "%.1f วิ (< %ds) รออีก %.1f วิ",
                            ip, sid, now - last, REVERT_TO_IDLE_SEC, REVERT_TO_IDLE_SEC - (now - last))
                continue   # รถเพิ่งผ่าน — ให้ข้อความโชว์ครบ REVERT_TO_IDLE_SEC ก่อน
            result = set_multiscene_text(cfg, idle_text, sid=sid, message2=idle_text2,
                                          reset_line2_datetime=(idle_text2 is None))
            if not result.get("ok"):
                logger.warning("[led] watchdog: %s sid=%d idle re-assert FAILED "
                               "(จะลองใหม่รอบหน้า): %s", ip, sid, result.get("body"))
                continue
            readback = _read_back_show_text(cfg, 1, sid, 1)
            if readback == idle_text:
                logger.info("[led] watchdog: %s sid=%d re-assert %s OK (readback ตรงกัน: %r)",
                            ip, sid, idle_scene, readback)
            else:
                logger.warning("[led] watchdog: %s sid=%d PUT ตอบ OK แต่ readback ไม่ตรง "
                               "(ส่ง %r แต่อ่านกลับมาได้ %r) — กล้องอาจไม่ได้เก็บค่าจริง "
                               "หรือมี process อื่นเขียนทับพร้อมกัน", ip, sid, idle_text, readback)


def trigger_scene_async(cfg: dict, scene: str, ctx: dict) -> None:
    """เรียกจาก anpr_listener.py / cashier.py — ยิง LED ในเธรดแยกเสมอ ไม่บล็อก request หลัก
    (เปิดไม้กั้น/บันทึก event/คิดเงิน ต้องเร็วที่สุด ไม่รอ LED ตอบ)

    หลังยิงสำเร็จ บันทึกเวลาไว้ให้ led_watchdog_tick "เว้น" ไม่เขียน Idle ทับภายใน
    REVERT_TO_IDLE_SEC วิ — พ้นช่วงนั้น loop จะเคลียร์กลับ Idle ให้เองอัตโนมัติ
    """
    def _run():
        try:
            from app.database import SessionLocal
            with SessionLocal() as db:
                led_config = load_led_config(db)
            sid = push_scene(cfg, scene, ctx, led_config)
        except Exception as e:  # noqa: BLE001
            logger.warning("[led] trigger_scene_async(%s) failed: %s", scene, e)
            return

        if not sid or scene in ("idle_in", "idle_out"):
            return

        ip = cfg.get("ip") or ""
        with _state_lock:
            _last_show_ts[(ip, sid)] = time.monotonic()

    threading.Thread(target=_run, daemon=True, name="led-push").start()


def push_idle_to_all_cameras(db, led_config: dict | None = None) -> None:
    """ยิงข้อความ "ไม่มีรถ" (sid=2) ไปทุกกล้องที่ enabled อยู่ — ต่างจาก scene อื่นตรงที่ไม่มี
    ANPR event มา trigger ให้ (ไม่มีรถ = ไม่มี push จากกล้องเลย) เรียกตอนบันทึก led_config ใน
    Settings เพื่อให้ "แก้แล้วใช้ได้เลย" เหมือน trust-list sync — ทำใน background thread เสมอ
    """
    from app.config import CAMERA_DIRECTION
    from app.models import CameraConfig

    if led_config is None:
        led_config = load_led_config(db)

    cameras = db.query(CameraConfig).filter(CameraConfig.enabled == True).all()  # noqa: E712
    cfgs = [{"ip": c.ip, "port": c.port, "username": c.username, "password": c.password,
             "direction": CAMERA_DIRECTION.get(c.key, "in")} for c in cameras]

    def _run():
        for cfg in cfgs:
            try:
                idle_scene = "idle_out" if cfg["direction"] == "out" else "idle_in"
                push_scene(cfg, idle_scene, {}, led_config)
                # บันทึกค่าใน Settings = จุดตั้งต้นใหม่ — เคลียร์เวลากันเขียนทับของกล้องตัวนี้
                # ให้ loop ยิง Idle ทับ sid 1/3 ได้ทันทีรอบถัดไป ไม่ต้องรอครบ REVERT_TO_IDLE_SEC
                ip = cfg.get("ip") or ""
                with _state_lock:
                    for sid in (1, 3):
                        _last_show_ts.pop((ip, sid), None)
            except Exception as e:  # noqa: BLE001
                logger.warning("[led] push_idle_to_all_cameras: %s failed: %s", cfg.get("ip"), e)

    threading.Thread(target=_run, daemon=True, name="led-idle-push").start()
