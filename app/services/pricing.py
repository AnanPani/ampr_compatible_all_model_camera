"""
Pricing engine — คิดค่าจอดตาม mode ต่อ (ประเภทรถ × ระดับสมาชิก)
=================================================================
โครงสร้าง pricing_config (เก็บ JSON ใน SystemSetting key 'pricing_config'):
{
  "car": {
    "vip":     {"mode": "free"},                                         # ฟรีตลอดชีพ
    "member":  {"mode": "monthly", "monthly_fee": 1000},                 # รายเดือน — exit ไม่เก็บเงิน
    "visitor": {"mode": "hourly", "free_minutes": 10, "hourly_rate": 20, "daily_cap": 200}
  },
  "motorcycle": { ... }
}

Modes:
- "free"     — ฟรีเสมอ (VIP)
- "monthly"  — รายเดือน (Member) → fee = 0 ตอน exit, monthly_fee ใช้ในรายงาน/billing แยก
- "hourly"   — รายชั่วโมง (Visitor):
    ฟรี N นาทีแรก แล้ว ceil((duration - free)/60) * hourly_rate
    capped ที่ ceil(duration / 1440) * daily_cap  (1 วัน = 24 ชม.)
"""
from __future__ import annotations

import json
import math

VEHICLE_TYPES = ("car", "motorcycle")
MEMBER_LEVELS = ("vip", "member", "visitor")

# ป้าย Unknown (อ่านไม่ออก/ไม่อยู่ในลิสต์) — ฟรี 30 นาที แล้วคิดรายชั่วโมงปัดขึ้น
UNKNOWN_FREE_MINUTES = 30

# ดีฟอลต์ตอน seed ครั้งแรก
# คิดเต็มเวลา — ไม่มีช่วงฟรีตอนเริ่ม (free_minutes = 0) ส่วนลดมาจาก "ตราประทับ" อย่างเดียว
DEFAULT_PRICING = {
    "car": {
        "vip":     {"mode": "free"},
        "member":  {"mode": "monthly", "monthly_fee": 1000},
        "visitor": {"mode": "hourly",  "free_minutes": 0, "hourly_rate": 20, "daily_cap": 200},
    },
    "motorcycle": {
        "vip":     {"mode": "free"},
        "member":  {"mode": "monthly", "monthly_fee": 500},
        "visitor": {"mode": "hourly",  "free_minutes": 0, "hourly_rate": 10, "daily_cap": 100},
    },
}


def _migrate_legacy_rule(rule: dict) -> dict:
    """แปลง format เก่า (free/beyond/tiers) → format ใหม่ (mode-based)
    ใช้เป็น hourly mode เพื่อความเข้ากันได้
    """
    if not isinstance(rule, dict) or "mode" in rule:
        return rule
    if "free" in rule or "tiers" in rule or "beyond" in rule:
        return {
            "mode": "hourly",
            "free_minutes": int(rule.get("free", 30) or 0),
            "hourly_rate": float(rule.get("beyond", 20) or 0),
            "daily_cap": 0,  # 0 = ไม่มี cap (legacy ไม่เคยมี cap)
        }
    return rule

# ส่วนลดตราประทับ (%) — ต่อ ประเภทรถ × ระดับสมาชิก
# ใส่ค่าทดลองให้ดูตัวอย่างความหลากหลาย
DEFAULT_DISCOUNT = {
    "car": {
        "vip":     100,    # VIP ฟรีเลย
        "member":  50,     # สมาชิก ลด 50%
        "visitor": 25,     # ลูกค้าทั่วไป ลด 25%
    },
    "motorcycle": {
        "vip":     100,
        "member":  50,
        "visitor": 30,
    },
}


DEFAULT_RECEIPT = {
    "shop_name": "ลานจอดรถ",
    # เงื่อนไขการจอด — แสดงบนใบสลิป (สูงสุด 10 บรรทัด บรรทัดละ ≤40 ตัวอักษร)
    "conditions": [
        "กรุณาจอดในช่องที่กำหนด",
        "ห้ามจอดขวางทางเข้า-ออก",
        "ทางลานจอดไม่รับผิดชอบกรณีสูญหาย",
        "กรุณาเก็บสลิปไว้แสดงเมื่อออก",
    ],
}


def _rule_for(config: dict, vehicle_type: str | None, member_level: str | None) -> dict:
    """ดึงกฎของ (ประเภทรถ, ระดับสมาชิก) — fallback เป็น visitor/car ถ้าไม่เจอ"""
    vt = vehicle_type if vehicle_type in VEHICLE_TYPES else "car"
    ml = member_level if member_level in MEMBER_LEVELS else "visitor"
    vt_cfg = config.get(vt) or DEFAULT_PRICING[vt]
    rule = vt_cfg.get(ml) or vt_cfg.get("visitor") or DEFAULT_PRICING[vt]["visitor"]
    return _migrate_legacy_rule(rule)


def _fmt_dur(minutes: int) -> str:
    """แปลงนาที → ข้อความ '4 ชม.' / '15 นาที' / '1 ชม. 30 นาที'"""
    minutes = max(0, int(minutes or 0))
    h, m = divmod(minutes, 60)
    if h and m:
        return f"{h} ชม. {m} นาที"
    if h:
        return f"{h} ชม."
    return f"{m} นาที"


def compute_fee(duration_min: int, rule: dict) -> tuple[float, list[str]]:
    """คืน (ค่าจอด, รายการ breakdown สำหรับสลิป) ตาม mode ของกฎ"""
    rule = _migrate_legacy_rule(rule or {})
    mode = rule.get("mode", "hourly")
    duration_min = max(0, int(duration_min or 0))

    # ---- VIP: ฟรีตลอด ----
    if mode == "free":
        return 0.0, ["VIP — ฟรีค่าจอด"]

    # ---- Member: จ่ายรายเดือน → exit ไม่เก็บเงิน ----
    if mode == "monthly":
        monthly = float(rule.get("monthly_fee", 0) or 0)
        breakdown = [
            "Member — ชำระแบบรายเดือน",
            f"ค่าจอดรายเดือน {monthly:.0f} บาท (ไม่เก็บที่ตู้)",
        ]
        return 0.0, breakdown

    # ---- Visitor: รายชั่วโมง + เหมาจ่ายต่อวัน ----
    free_min = int(rule.get("free_minutes", 0) or 0)
    rate = float(rule.get("hourly_rate", 0) or 0)
    cap = float(rule.get("daily_cap", 0) or 0)

    breakdown: list[str] = []
    if free_min:
        breakdown.append(f"ฟรี {_fmt_dur(free_min)}แรก")

    if duration_min <= free_min:
        breakdown.append("อยู่ในช่วงฟรี — ไม่มีค่าใช้จ่าย")
        return 0.0, breakdown

    # ปัดขึ้นจาก "เวลาจอดรวมทั้งหมด" ตามเงื่อนไขลูกค้า:
    # เกินชั่วโมงแม้ 1 นาที ให้คิดเต็มชั่วโมง (เช่น 2 ชม. 1 นาที = 3 ชม.)
    # ช่วงฟรีเป็นเพียง "ผ่อนผันช่วงต้น" — ถ้าจอดนานกว่าช่วงฟรีแล้วคิดจากเวลารวม
    hours = math.ceil(duration_min / 60)
    raw_fee = hours * rate
    breakdown.append(f"จอด {_fmt_dur(duration_min)} = {hours} ชม. × {rate:.0f} = {raw_fee:.0f} บาท")

    # ถ้ามี daily_cap → เหมาจ่ายต่อวัน (1 วัน = 24 ชม.)
    if cap > 0:
        days = max(1, math.ceil(duration_min / 1440))
        max_total = days * cap
        if raw_fee >= max_total:
            day_label = f"{days} วัน × {cap:.0f}" if days > 1 else f"{cap:.0f}"
            breakdown.append(f"ครบยอดเหมาจ่าย {day_label} = {max_total:.0f} บาท (ไม่เกิน cap)")
            return max_total, breakdown
        breakdown.append(f"(เพดานเหมาจ่าย {days} วัน × {cap:.0f} = {max_total:.0f} บาท)")

    return raw_fee, breakdown


def quote(config: dict, duration_min: int, vehicle_type: str | None,
          member_level: str | None) -> dict:
    """รวม helper: หา rule + คิดเงิน คืน dict พร้อมใช้"""
    rule = _rule_for(config, vehicle_type, member_level)
    fee, breakdown = compute_fee(duration_min, rule)
    return {
        "fee": fee,
        "free_minutes": int(rule.get("free_minutes", 0) or 0),
        "hourly_rate": float(rule.get("hourly_rate", 0) or 0),
        "mode": rule.get("mode", "hourly"),
        "breakdown": breakdown,
    }


def quote_unknown(config: dict, duration_min: int, vehicle_type: str | None) -> dict:
    """ป้าย Unknown: ฟรี UNKNOWN_FREE_MINUTES (30 นาที) แล้วคิดรายชั่วโมงปัดขึ้น
    ใช้เรท/เพดานเหมาจ่ายของ visitor ตามประเภทรถ แต่ override ช่วงฟรีเป็น 30 นาที
    """
    rule = dict(_rule_for(config, vehicle_type, "visitor"))
    rule["mode"] = "hourly"
    rule["free_minutes"] = UNKNOWN_FREE_MINUTES
    fee, breakdown = compute_fee(duration_min, rule)
    return {
        "fee": fee,
        "free_minutes": int(rule.get("free_minutes", 0) or 0),
        "hourly_rate": float(rule.get("hourly_rate", 0) or 0),
        "mode": "hourly",
        "breakdown": breakdown,
    }


def load_pricing(db) -> dict:
    """อ่าน pricing_config จาก DB (คืนดีฟอลต์ถ้ายังไม่ตั้ง)"""
    from app.models import SystemSetting
    row = db.query(SystemSetting).filter(SystemSetting.key == "pricing_config").first()
    if not row or not row.value:
        return DEFAULT_PRICING
    try:
        return json.loads(row.value)
    except (ValueError, TypeError):
        return DEFAULT_PRICING


def load_discount(db) -> dict:
    """อ่าน discount_config (เปอร์เซ็นต์ตราประทับ) จาก DB"""
    from app.models import SystemSetting
    row = db.query(SystemSetting).filter(SystemSetting.key == "discount_config").first()
    if not row or not row.value:
        return DEFAULT_DISCOUNT
    try:
        cfg = json.loads(row.value)
        # merge เผื่อ key หาย: ใช้ default เติม
        out = {vt: {ml: DEFAULT_DISCOUNT[vt][ml] for ml in MEMBER_LEVELS} for vt in VEHICLE_TYPES}
        for vt in VEHICLE_TYPES:
            for ml in MEMBER_LEVELS:
                if vt in cfg and ml in cfg[vt]:
                    out[vt][ml] = cfg[vt][ml]
        return out
    except (ValueError, TypeError):
        return DEFAULT_DISCOUNT


def discount_percent(config: dict, vehicle_type: str | None, member_level: str | None) -> float:
    """หา % ส่วนลดสำหรับ (vehicle × member) — fallback ถ้าไม่เจอ"""
    vt = vehicle_type if vehicle_type in VEHICLE_TYPES else "car"
    ml = member_level if member_level in MEMBER_LEVELS else "visitor"
    try:
        return float(config[vt][ml])
    except (KeyError, TypeError, ValueError):
        return float(DEFAULT_DISCOUNT[vt][ml])


def load_receipt(db) -> dict:
    from app.models import SystemSetting
    row = db.query(SystemSetting).filter(SystemSetting.key == "receipt_config").first()
    if not row or not row.value:
        return DEFAULT_RECEIPT
    try:
        return {**DEFAULT_RECEIPT, **json.loads(row.value)}
    except (ValueError, TypeError):
        return DEFAULT_RECEIPT
