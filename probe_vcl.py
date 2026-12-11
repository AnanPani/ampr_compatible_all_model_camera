# -*- coding: utf-8 -*-
"""
รันสคริปต์นี้จากเครื่อง server ที่ต่อ LAN เดียวกับกล้อง เพื่อดูว่าทำไม sync ทะเบียนเข้ากล้อง
(hikvision_trust_list.py) ไม่ทำงาน — ยิง PUT/DELETE /ISAPI/ITC/Entrance/VCL ตรง ๆ แล้วพิมพ์
HTTP status + response XML เต็ม ๆ ออกมาให้ดู (เหมือนตอน debug ปุ่มเปิดไม้กั้นที่เจอว่า
endpoint ผิดจาก statusCode/subStatusCode ที่กล้องตอบกลับ)

แก้ USERNAME/PASSWORD/IPS ให้ตรงเครื่องจริงก่อนรัน
"""
import requests

USERNAME = "admin"
PASSWORD = "abcd@2512"
IPS = ["192.168.1.191", "192.168.1.192", "192.168.1.193", "192.168.1.194"]
TEST_PLATE = "TESTSYNC01"

auth = requests.auth.HTTPDigestAuth(USERNAME, PASSWORD)

insert_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<SetVCLData>
<VCLDataList>
<singleVCLData>
<id>0</id>
<runNum>0</runNum>
<listType>0</listType>
<plateNum>{TEST_PLATE}</plateNum>
<cardNo/>
<startTime>0000-00-00T00:00:00Z</startTime>
<endTime>0000-00-00T00:00:00Z</endTime>
</singleVCLData>
</VCLDataList>
</SetVCLData>"""

delete_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<VCLDelCond>
<delVCLCond>1</delVCLCond>
<plateNum>{TEST_PLATE}</plateNum>
<plateColor>0</plateColor>
<plateType>0</plateType>
<cardNo/>
</VCLDelCond>"""

for ip in IPS:
    print(f"==== {ip} ====")
    base = f"http://{ip}:80"

    # 1) capabilities — เช็คก่อนว่ากล้องรุ่นนี้รองรับ VCL endpoint นี้ไหม
    try:
        r = requests.get(f"{base}/ISAPI/ITC/Entrance/capabilities", auth=auth, timeout=5)
        print(f"[Entrance/capabilities] status={r.status_code}")
        print(r.text[:1500])
    except Exception as e:
        print(f"[Entrance/capabilities] ERROR: {e}")
    print()

    # 2) PUT insert ทะเบียนทดสอบ
    try:
        r = requests.put(
            f"{base}/ISAPI/ITC/Entrance/VCL",
            data=insert_xml.encode("utf-8"),
            auth=auth, timeout=8,
            headers={"Content-Type": "application/xml"},
        )
        print(f"[VCL insert] status={r.status_code}")
        print(r.text[:1500])
    except Exception as e:
        print(f"[VCL insert] ERROR: {e}")
    print()

    # 3) DELETE ทะเบียนทดสอบ (เก็บกวาด)
    try:
        r = requests.delete(
            f"{base}/ISAPI/ITC/Entrance/VCL",
            data=delete_xml.encode("utf-8"),
            auth=auth, timeout=8,
            headers={"Content-Type": "application/xml"},
        )
        print(f"[VCL delete] status={r.status_code}")
        print(r.text[:1500])
    except Exception as e:
        print(f"[VCL delete] ERROR: {e}")

    print()
