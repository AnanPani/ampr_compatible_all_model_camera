"""Smoke test for the merged multi-vendor ANPR app (run against a live server).

usage: python _tools/smoke_vendor.py [base_url]
"""
import json
import sys

import requests

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099").rstrip("/")
FAIL = []


def check(name, cond, extra=""):
    mark = "OK  " if cond else "FAIL"
    print(f"[{mark}] {name}{(' — ' + str(extra)) if extra else ''}")
    if not cond:
        FAIL.append(name)


def main():
    s = requests.Session()
    r = s.post(f"{BASE}/api/auth/login", json={"username": "admin", "password": "admin123"})
    check("login", r.status_code == 200, r.status_code)
    tok = r.json()["access_token"]
    s.headers["Authorization"] = f"Bearer {tok}"

    # ---- 1. default vendor ----
    d = s.get(f"{BASE}/api/settings/device").json()
    check("device endpoint", d.get("vendor") in ("dahua", "excelsoo", "hikvision"), d.get("vendor"))
    print("     vendor =", d["vendor"], "|", d["label"])

    # ---- 2. switch to dahua ----
    r = s.put(f"{BASE}/api/settings/device",
              json={"vendor": "dahua", "barrier_enabled": True, "trust_list_enabled": True})
    check("set vendor=dahua", r.status_code == 200 and r.json()["vendor"] == "dahua", r.text[:120])
    check("capabilities dahua (no LED)", r.json()["has_led"] is False)
    check("healthz reflects vendor", s.get(f"{BASE}/healthz").json()["vendor"] == "dahua")

    # dahua push accepted (unknown camera IP -> ack Result False, still 200)
    r = s.post(f"{BASE}/NotificationInfo/TollgateInfo",
               json={"IPAddress": "10.9.9.9", "Plate": {"PlateNumber": "1กก2345"}})
    check("dahua push accepted", r.status_code == 200 and "Result" in r.text, r.text[:120])

    # other vendors' endpoints must be inert while dahua is selected
    r = s.post(f"{BASE}/hikvision/event", data=b"<x/>")
    check("hikvision push ignored (dahua active)", r.status_code == 200 and r.text.strip() == "OK")
    r = s.post(f"{BASE}/excelsoo/push", data={"type": "heartbeat", "cam_ip": "192.168.1.64"})
    check("excelsoo push ignored (dahua active)", r.status_code == 200 and "gpio_data" not in r.text,
          r.text[:120])

    # ---- 3. trust list per vendor (no cameras reachable -> skipped, but shape ok) ----
    for v in ("dahua", "excelsoo", "hikvision"):
        s.put(f"{BASE}/api/settings/device",
              json={"vendor": v, "barrier_enabled": True, "trust_list_enabled": True})
        r = s.post(f"{BASE}/api/cameras/trust-list/sync")
        ok = r.status_code == 200 and r.json().get("vendor") == v
        res = (r.json().get("results") or [{}])[0] if r.status_code == 200 else {}
        check(f"trust-list sync [{v}]", ok, list(res.keys())[:6])
        r = s.get(f"{BASE}/api/cameras/trust-list/dump/car_entry")
        check(f"trust-list dump [{v}]", r.status_code == 200 and "ok" in r.json(),
              r.json().get("reason") or r.json().get("source"))

    # ---- 4. excelsoo event end-to-end (event must be recorded) ----
    s.put(f"{BASE}/api/settings/device",
          json={"vendor": "excelsoo", "barrier_enabled": True, "trust_list_enabled": True})
    # ทะเบียนที่อยู่ใน allow list เท่านั้นถึงจะสั่งเปิดไม้กั้น
    s.post(f"{BASE}/api/plates", json={"license_plate": "9กท7788", "list_type": "allow",
                                       "member_type": "vip", "owner_name": "ทดสอบ"})
    r = s.post(f"{BASE}/excelsoo/push", data={
        "type": "online", "cam_ip": "192.168.1.64", "plate_num": "9กท7788",
        "confidence": "20", "vdc_type": "in",
    })
    body = r.json() if "json" in r.headers.get("content-type", "") else {}
    check("excelsoo online event ack", r.status_code == 200 and body.get("error_num") == 0, r.text[:160])
    check("excelsoo gate command in response", "gpio_data" in body, body.keys())

    ev = s.get(f"{BASE}/api/events", params={"limit": 5}).json()
    items = ev if isinstance(ev, list) else (ev.get("items") or ev.get("events") or [])
    plates = [e.get("license_plate") for e in items]
    check("event recorded from excelsoo push", "9กท7788" in plates, plates)

    # ---- 5. barrier switch OFF ----
    s.put(f"{BASE}/api/settings/device",
          json={"vendor": "excelsoo", "barrier_enabled": False, "trust_list_enabled": True})
    r = s.post(f"{BASE}/excelsoo/push", data={
        "type": "online", "cam_ip": "192.168.1.64", "plate_num": "8ขค1122",
    })
    body = r.json() if "json" in r.headers.get("content-type", "") else {}
    check("barrier OFF -> no gpio_data", r.status_code == 200 and "gpio_data" not in body, body)

    # ---- 6. back to hikvision + LED endpoint guard ----
    s.put(f"{BASE}/api/settings/device",
          json={"vendor": "excelsoo", "barrier_enabled": True, "trust_list_enabled": True})
    r = s.post(f"{BASE}/api/cameras/car_entry/led/test", json={"message": "x"})
    check("LED test blocked for non-Hikvision", r.status_code == 400, r.status_code)
    s.put(f"{BASE}/api/settings/device",
          json={"vendor": "hikvision", "barrier_enabled": True, "trust_list_enabled": True})
    r = s.get(f"{BASE}/api/settings/device")
    check("back to hikvision", r.json()["vendor"] == "hikvision")
    r = s.post(f"{BASE}/hikvision/event", data=b"<EventNotificationAlert/>")
    check("hikvision push accepted (hikvision active)", r.status_code == 200)
    r = s.get(f"{BASE}/api/settings/led")
    check("LED config endpoint", r.status_code == 200 and "scenes" in r.json())

    # ---- 7. camera config CRUD keeps working ----
    cams = s.get(f"{BASE}/api/cameras/config").json()
    check("camera config list", len(cams) == 4, len(cams))
    one = next(c for c in cams if c["key"] == "car_entry")
    one["name"] = one["name"]
    r = s.put(f"{BASE}/api/cameras/config/car_entry", json=one)
    check("camera config update", r.status_code == 200, r.status_code)

    print("\n=== FAILED:", FAIL if FAIL else "none", "===")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
