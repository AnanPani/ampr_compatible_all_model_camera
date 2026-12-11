"""
Plate matching helper — เทียบทะเบียนแบบ "ยอมรับความต่างเล็กน้อย" สำหรับ VIP/Member เท่านั้น
================================================================================
ปัญหาที่พบ: กล้อง ANPR บางครั้งอ่านทะเบียนออกมาต่างจากที่พนักงานลงทะเบียนไว้เล็กน้อย
(ช่องว่าง/ขีดคั่น/จุด ไม่ตรงกัน เช่น "1กข 2345" vs "1กข2345") ทำให้ exact-match หา PlateList
ไม่เจอ แม้ภาพที่เห็นจะเป็นทะเบียนเดียวกันชัดเจน — ผลคือสมาชิกถูกมองว่าเป็น "รถนอก" แล้วถูกคิดเงิน
ทั้งที่ลงทะเบียนไว้ถูกต้องแล้ว

ทางแก้: ลองหาแบบตรงตัว (exact, ใช้ index, เร็ว) ก่อนเสมอ — ถ้าไม่เจอค่อย fallback ไปเทียบแบบ
"normalize" (ตัดช่องว่าง/ขีด/จุด + แปลงเลขเต็มความกว้าง) เฉพาะกับกลุ่ม VIP/Member เท่านั้น
(ไม่ scan ทั้งตาราง Visitor/Blacklist ที่อาจมีเป็นพันแถว — กันกระทบความเร็วตอนเปิดไม้กั้นให้รถทั่วไป
ที่ไม่ได้ลงทะเบียนไว้ ซึ่งเป็นเคสส่วนใหญ่ที่จะ miss การค้นหาแบบตรงตัวอยู่แล้วเป็นปกติ)
"""
from __future__ import annotations

import re


def normalize_plate(raw: str | None) -> str:
    """ตัดช่องว่าง/ขีด/จุด ทั้งหมด + แปลงเลขเต็มความกว้างเป็นเลขอารบิกปกติ + ตัวพิมพ์ใหญ่
    ใช้เทียบเท่านั้น ไม่ใช้บันทึกทับค่าเดิมในฐานข้อมูล (กันกระทบของเดิมที่มีอยู่)
    """
    if not raw:
        return ""
    s = raw.strip()
    s = s.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    s = re.sub(r"[\s\-\._]+", "", s)
    return s.upper()


def find_member_plate_fallback(db, plate: str):
    """Fallback เฉพาะกลุ่ม VIP/Member (จำนวนน้อย ปลอดภัยต่อความเร็ว) — ใช้ตอน exact-match
    หา PlateList ไม่เจอ คืน PlateList row แรกที่ normalize แล้วตรงกัน หรือ None
    """
    from app.models import PlateList

    target = normalize_plate(plate)
    if not target:
        return None
    candidates = db.query(PlateList).filter(PlateList.member_type.in_(["vip", "member"])).all()
    for row in candidates:
        if normalize_plate(row.license_plate) == target:
            return row
    return None
