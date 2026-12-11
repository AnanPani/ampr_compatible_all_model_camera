# -*- coding: utf-8 -*-
"""
รันสคริปต์นี้จากเครื่อง server ที่ต่อ LAN เดียวกับกล้อง (192.168.1.191-194)
เพื่อเช็คว่าแต่ละตัวต่อ ISAPI ได้ไหม + ดู IO output ID จริงสำหรับควบคุมไม้กั้น
"""
import requests

USERNAME = "admin"
PASSWORD = "abcd@2512"
IPS = ["192.168.1.191", "192.168.1.192", "192.168.1.193", "192.168.1.194"]

auth = requests.auth.HTTPDigestAuth(USERNAME, PASSWORD)

for ip in IPS:
    print(f"==== {ip} ====")
    base = f"http://{ip}:80"

    try:
        r = requests.get(f"{base}/ISAPI/System/deviceInfo", auth=auth, timeout=5)
        print(f"[deviceInfo] status={r.status_code}")
        print(r.text[:500])
    except Exception as e:
        print(f"[deviceInfo] ERROR: {e}")

    try:
        r = requests.get(f"{base}/ISAPI/System/IO/outputs", auth=auth, timeout=5)
        print(f"[IO/outputs] status={r.status_code}")
        print(r.text[:1000])
    except Exception as e:
        print(f"[IO/outputs] ERROR: {e}")

    try:
        r = requests.get(f"{base}/ISAPI/System/IO/capabilities", auth=auth, timeout=5)
        print(f"[IO/capabilities] status={r.status_code}")
        print(r.text[:1000])
    except Exception as e:
        print(f"[IO/capabilities] ERROR: {e}")

    print()
