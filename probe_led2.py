# -*- coding: utf-8 -*-
"""
รันสคริปต์นี้ต่อจาก probe_led.py — เจอแล้วว่ากล้องรองรับ Multi-Scene LED
(isSupportLEDConfigurationsMultiScene=true) ซึ่งน่าจะเป็นตัวที่จอจริงฟังคำสั่งอยู่
(ต่างจาก LEDConfiguration พื้นฐานที่ยิงสำเร็จแต่จอไม่ขึ้น)

สคริปต์นี้ GET อย่างเดียว (อ่านค่าปัจจุบัน ไม่เขียนอะไร) เพื่อดูโครงสร้าง config จริงก่อน
ค่อยลองเขียนแบบเจาะจงในรอบถัดไป

แก้ USERNAME/PASSWORD/IPS ให้ตรงเครื่องจริงก่อนรัน
"""
import requests

USERNAME = "admin"
PASSWORD = "abcd@2512"
IPS = ["192.168.1.191"]  # ลองตัวเดียวก่อนพอ (ทุกตัวรุ่น/เฟิร์มแวร์เดียวกัน)

auth = requests.auth.HTTPDigestAuth(USERNAME, PASSWORD)

for ip in IPS:
    print(f"==== {ip} ====")
    base = f"http://{ip}:80"

    # 1) capabilities ของ multi-scene — โครงสร้าง field ทั้งหมดที่ตั้งได้
    try:
        r = requests.get(f"{base}/ISAPI/Parking/channels/1/LEDConfigurations/multiScene/capabilities?format=json",
                         auth=auth, timeout=6)
        print(f"[multiScene/capabilities] status={r.status_code}")
        print(r.text)
    except Exception as e:
        print(f"[multiScene/capabilities] ERROR: {e}")
    print()

    # 2) ค่าปัจจุบันของ scene 1 (มักเป็น passingVehicle) และ scene 2 (มักเป็น noVehicle)
    for sid in (1, 2, 3, 4):
        try:
            r = requests.get(f"{base}/ISAPI/Parking/channels/1/LEDConfigurations/multiScene/{sid}?format=json",
                             auth=auth, timeout=6)
            print(f"[multiScene/{sid}] status={r.status_code}")
            print(r.text)
        except Exception as e:
            print(f"[multiScene/{sid}] ERROR: {e}")
        print()

    # 3) sceneUI / general LED capabilities ของกล้อง (ตัวเดิม) เผื่อมี netScreenID จริงระบุไว้
    try:
        r = requests.get(f"{base}/ISAPI/Parking/channels/1/LEDConfiguration?id=1",
                         auth=auth, timeout=6)
        print(f"[LEDConfiguration id=1 GET] status={r.status_code}")
        print(r.text)
    except Exception as e:
        print(f"[LEDConfiguration id=1 GET] ERROR: {e}")
