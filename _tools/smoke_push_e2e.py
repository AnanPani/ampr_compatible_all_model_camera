"""End-to-end push tests for Dahua (JSON) and Hikvision (XML/multipart) while each vendor is active."""
import sys
import time

import requests

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099").rstrip("/")
FAIL = []


def check(name, cond, extra=""):
    print(f"[{'OK  ' if cond else 'FAIL'}] {name}{(' — ' + str(extra)) if extra else ''}")
    if not cond:
        FAIL.append(name)


s = requests.Session()
tok = s.post(f"{BASE}/api/auth/login",
             json={"username": "admin", "password": "admin123"}).json()["access_token"]
s.headers["Authorization"] = f"Bearer {tok}"

# เตรียมทะเบียน allow + สมาชิก VIP
s.post(f"{BASE}/api/plates", json={"license_plate": "7กข4455", "list_type": "allow",
                                   "member_type": "vip", "owner_name": "E2E"})

# ---------------- Dahua ----------------
s.put(f"{BASE}/api/settings/device",
      json={"vendor": "dahua", "barrier_enabled": True, "trust_list_enabled": True})
payload = {
    "DeviceID": "dahua-e2e", "IPAddress": "192.168.1.64",
    "SnapInfo": {"Direction": "Obverse", "LanNo": 1},
    "Plate": {"PlateNumber": "7กข4455", "PlateColor": "Blue", "Confidence": 200},
    "Vehicle": {"VehicleType": "PassengerCar"},
    "Picture": {"NormalPic": {"Content": ""}},
}
r = s.post(f"{BASE}/NotificationInfo/TollgateInfo", json=payload)
b = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
check("dahua TollgateInfo 200", r.status_code == 200, r.status_code)
check("dahua reply has OpenStrobe", "OpenStrobe" in b, b)
check("dahua reply plate echoed", b.get("PlateNumber") == "7กข4455", b.get("PlateNumber"))

ev = s.get(f"{BASE}/api/events", params={"limit": 10}).json()
items = ev if isinstance(ev, list) else (ev.get("items") or [])
hit = [e for e in items if e.get("license_plate") == "7กข4455"]
check("dahua event recorded", bool(hit), len(items))
if hit:
    print("     dahua event:", {k: hit[0][k] for k in ("license_plate", "list_status", "vehicle_type", "confidence")})
    check("dahua confidence normalised (0-255 -> %)", hit[0]["confidence"] == 78, hit[0]["confidence"])

# ---------------- กฎขาออก: ต้องจ่ายก่อนจึงเปิดไม้กั้น ----------------
# บั๊กที่แก้: รถ visitor/ยังไม่จ่าย ที่อยู่ใน allow list เคยถูกสั่งเปิดไม้กั้นขาออกทันที
# (OpenStrobe=true) ทำให้ออกฟรีทั้งที่ระบบคิดค่าจอดแล้ว — ตอนนี้ต้องเปิดเฉพาะ VIP/Member
# ที่ไม่ค้างชำระ (และขาเข้ายังเปิดให้ visitor ปกติ)
def add_plate(plate, list_type, mtype):
    r = s.post(f"{BASE}/api/plates", json={
        "license_plate": plate, "list_type": list_type, "member_type": mtype})
    # 200 = เพิ่มใหม่ / 400,409 = มีอยู่แล้ว (รันซ้ำได้)
    assert r.status_code == 200 or r.status_code in (400, 409), r.text


def push_dahua(ip, plate):
    body = {"DeviceID": "exit-rule", "IPAddress": ip, "SnapInfo": {"Direction": "Obverse"},
            "Plate": {"PlateNumber": plate, "Confidence": 200},
            "Vehicle": {"VehicleType": "PassengerCar"}}
    r = s.post(f"{BASE}/NotificationInfo/TollgateInfo", json=body)
    return r.json()


# กล้อง 1 ตัวมี cooldown กัน "คันเดิมอ่านซ้ำ" (default 3 วิ) — เว้นจังหวะให้พ้น cooldown
# ก่อนยิงเคสถัดไป ไม่งั้น event จะถูกตัดทิ้งและเห็นเป็น OpenStrobe=False
def push_dahua_next(ip, plate):
    time.sleep(3.5)
    return push_dahua(ip, plate)


add_plate("3กค5566", "allow", "visitor")     # ผู้มาติดต่อ (ต้องจ่าย)
add_plate("5กจ7788", "allow", "vip")         # VIP (ผ่านฟรี)
add_plate("4งจ9999", "block", "visitor")     # แบล็คลิสต์

s.put(f"{BASE}/api/settings/device",
      json={"vendor": "dahua", "barrier_enabled": True, "trust_list_enabled": True})

r = push_dahua_next("192.168.1.65", "3กค5566")
check("EXIT visitor -> gate NOT opened", r.get("OpenStrobe") is False, r.get("OpenStrobe"))
r = push_dahua_next("192.168.1.64", "3กค5566")
check("ENTRY visitor -> gate opened", r.get("OpenStrobe") is True, r.get("OpenStrobe"))
r = push_dahua_next("192.168.1.65", "5กจ7788")
check("EXIT vip -> gate opened (free)", r.get("OpenStrobe") is True, r.get("OpenStrobe"))
r = push_dahua_next("192.168.1.65", "4งจ9999")
check("EXIT blocked -> gate NOT opened", r.get("OpenStrobe") is False, r.get("OpenStrobe"))
r = push_dahua_next("192.168.1.65", "9ขล0000")
check("EXIT unknown -> gate NOT opened", r.get("OpenStrobe") is False, r.get("OpenStrobe"))

# ---------------- Hikvision ----------------
s.put(f"{BASE}/api/settings/device",
      json={"vendor": "hikvision", "barrier_enabled": True, "trust_list_enabled": True})
xml = """<?xml version="1.0" encoding="utf-8"?>
<EventNotificationAlert version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema">
  <ipAddress>192.168.1.64</ipAddress>
  <eventType>ANPR</eventType>
  <ANPR>
    <licensePlate>7กข4455</licensePlate>
    <confidenceLevel>93</confidenceLevel>
    <plateColor>blue</plateColor>
    <country>Thailand</country>
    <vehicleInfo><vehicleType>4</vehicleType></vehicleInfo>
  </ANPR>
</EventNotificationAlert>"""
r = s.post(f"{BASE}/hikvision/event/car_entry", data=xml.encode("utf-8"),
           headers={"Content-Type": "application/xml"})
check("hikvision event 200", r.status_code == 200 and r.text.strip() == "OK", r.text[:80])

ev = s.get(f"{BASE}/api/events", params={"limit": 10}).json()
items = ev if isinstance(ev, list) else (ev.get("items") or [])
hit = [e for e in items if e.get("license_plate") == "7กข4455"
       and e.get("camera_key") == "car_entry" and e.get("confidence") == 93]
check("hikvision event recorded", bool(hit), len(items))
if hit:
    print("     hikvision event:", {k: hit[0][k] for k in ("vehicle_type", "confidence", "direction")})
    check("hikvision vehicleType 4 -> motorcycle", hit[0]["vehicle_type"] == "motorcycle",
          hit[0]["vehicle_type"])

# multipart variant (as real camera sends)
boundary = "----testboundary"
body = (
    f"--{boundary}\r\nContent-Disposition: form-data; name=\"event_log\"\r\n"
    "Content-Type: application/xml\r\n\r\n" + xml + "\r\n"
    f"--{boundary}--\r\n"
).encode("utf-8")
r = s.post(f"{BASE}/hikvision/event", data=body,
           headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
check("hikvision multipart event 200", r.status_code == 200, r.status_code)

print("\n=== FAILED:", FAIL if FAIL else "none", "===")
sys.exit(1 if FAIL else 0)
