# -*- coding: utf-8 -*-
"""
รันสคริปต์นี้จากเครื่อง server ที่ต่อ LAN เดียวกับกล้อง เพื่อดูว่าทำไมป้าย LED ไม่ทำงาน

ทดสอบ 2 ตระกูล ISAPI ที่เป็นไปได้:
  1) /ISAPI/Parking/channels/<ch>/LEDConfiguration   (ตระกูล "Parking" — ที่ hikvision_led.py ใช้อยู่)
  2) /ISAPI/ITC/Entrance/...                          (ตระกูลเดียวกับที่ปุ่มเปิดไม้กั้นใช้ได้จริง)
  3) เช็ค deviceInfo ดู model/firmware เต็ม ๆ ด้วย เผื่อมีคำใบ้ว่ารุ่นนี้รองรับอะไรบ้าง

แก้ USERNAME/PASSWORD/IPS ให้ตรงเครื่องจริงก่อนรัน
"""
import requests

USERNAME = "admin"
PASSWORD = "abcd@2512"
IPS = ["192.168.1.191", "192.168.1.192", "192.168.1.193", "192.168.1.194"]

auth = requests.auth.HTTPDigestAuth(USERNAME, PASSWORD)

led_xml = """<?xml version="1.0" encoding="utf-8"?>
<LEDConfiguration version="2.0">
<id>1</id>
<information>test</information>
<displayMode>left</displayMode>
<speedType>fast</speedType>
<showTime>6</showTime>
<fontSize>1</fontSize>
<fontColor>1</fontColor>
</LEDConfiguration>"""

for ip in IPS:
    print(f"==== {ip} ====")
    base = f"http://{ip}:80"

    # 0) deviceInfo เต็ม ๆ (ไม่ตัด) — ดู model/firmware
    try:
        r = requests.get(f"{base}/ISAPI/System/deviceInfo", auth=auth, timeout=5)
        print(f"[deviceInfo] status={r.status_code}")
        print(r.text)
    except Exception as e:
        print(f"[deviceInfo] ERROR: {e}")
    print()

    # 1) Parking LEDConfiguration capabilities
    try:
        r = requests.get(f"{base}/ISAPI/Parking/channels/1/LEDConfiguration/capabilities",
                         auth=auth, timeout=5)
        print(f"[Parking/LEDConfiguration/capabilities] status={r.status_code}")
        print(r.text[:1000])
    except Exception as e:
        print(f"[Parking/LEDConfiguration/capabilities] ERROR: {e}")
    print()

    # 2) Parking LEDConfiguration set (ลองจริง)
    try:
        r = requests.put(f"{base}/ISAPI/Parking/channels/1/LEDConfiguration",
                         params={"id": 1}, data=led_xml.encode("utf-8"),
                         auth=auth, timeout=8,
                         headers={"Content-Type": "application/xml"})
        print(f"[Parking/LEDConfiguration PUT] status={r.status_code}")
        print(r.text[:1000])
    except Exception as e:
        print(f"[Parking/LEDConfiguration PUT] ERROR: {e}")
    print()

    # 3) Parking module capabilities โดยรวม (เช็คว่า /ISAPI/Parking/... รองรับอะไรบ้าง)
    try:
        r = requests.get(f"{base}/ISAPI/Parking/capabilities", auth=auth, timeout=5)
        print(f"[Parking/capabilities] status={r.status_code}")
        print(r.text[:1500])
    except Exception as e:
        print(f"[Parking/capabilities] ERROR: {e}")
    print()

    # 4) ITC/Entrance capabilities เต็ม ๆ (ไม่ตัด) — ดูว่ามีฟิลด์ที่เกี่ยวกับ LED/screen ไหม
    #    (ตระกูลนี้คือตระกูลที่ barrierGateCtrl ใช้ได้จริงกับกล้องตัวนี้)
    try:
        r = requests.get(f"{base}/ISAPI/ITC/Entrance/capabilities", auth=auth, timeout=5)
        print(f"[ITC/Entrance/capabilities] status={r.status_code}")
        print(r.text)
    except Exception as e:
        print(f"[ITC/Entrance/capabilities] ERROR: {e}")

    print()
