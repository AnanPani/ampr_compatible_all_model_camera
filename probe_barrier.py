"""
Dahua barrier-command probe
===========================
ยิงคำสั่งเปิดไม้กั้นหลายแบบที่ Dahua ITC ใช้กัน ไปที่กล้องจริง แล้วรายงาน HTTP status
ของแต่ละแบบ เพื่อหาว่ารุ่น DHI-ITC413-PW4D ตัวนี้รับคำสั่งแบบไหน

วิธีใช้ (รันที่เครื่อง server, venv เดียวกับโปรเจกต์):
    python probe_barrier.py car_entry
ถ้าไม่ใส่ key จะใช้ car_entry เป็นค่าเริ่มต้น

NOTE: คำสั่งที่ลองส่วนใหญ่เป็น "เปิด" จริง ๆ — ถ้าไม้กั้นยกขึ้นตอนรัน ถือว่าเจอคำสั่งที่ใช่
"""
import sys

import requests

from app.config import get_camera_cfg
from app.services.dahua_its import BARRIER_CGI_CANDIDATES


def raw_get(base_url, auth, path_with_query, timeout=8):
    """GET โดยคงวงเล็บ [ ] ตรง ๆ (กัน requests แปลงเป็น %5B)"""
    s = requests.Session()
    s.auth = auth
    prepped = s.prepare_request(requests.Request("GET", base_url))
    prepped.url = f"{base_url}{path_with_query}"
    return s.send(prepped, timeout=timeout)


def main():
    key = sys.argv[1] if len(sys.argv) > 1 else "car_entry"
    cfg = get_camera_cfg(key)
    if not cfg:
        print(f"ไม่พบ camera key: {key}")
        return

    base_url = f"http://{cfg['ip']}:{cfg['port']}"
    auth = requests.auth.HTTPDigestAuth(cfg["username"], cfg["password"])
    ch = cfg.get("barrier_gate_num", 1)
    print(f"== probing {key} @ {base_url} (channel/gate={ch}) ==\n")

    # ใช้ candidate list เดียวกับที่ app/services/dahua_its.py ใช้จริงตอน "เปิดไม้กั้นนอก push"
    # (ตัวไหนเจอ <== OK ก่อนจะถูกจำไว้ต่อกล้องอัตโนมัติ ไม่ต้องไล่ใหม่ทุกครั้ง)
    candidates = [tmpl.format(ch=ch) for tmpl in BARRIER_CGI_CANDIDATES] + [
        # --- snapManager manual snap (บางรุ่น) — ไม่เปิดไม้กั้น แค่เช็คว่ากล้องตอบ CGI ไหม ---
        f"/cgi-bin/trafficSnap.cgi?action=manualSnap&channel={ch}",
    ]

    for path in candidates:
        try:
            r = raw_get(base_url, auth, path)
            body = r.text.strip().replace("\r", " ").replace("\n", " ")[:120]
            mark = "  <== OK" if r.status_code < 400 else ""
            print(f"[{r.status_code}] {path}{mark}")
            if body:
                print(f"        body: {body}")
        except Exception as e:
            print(f"[ERR] {path}\n        {e}")
    print("\nเสร็จแล้ว — ดูบรรทัดที่ขึ้น <== OK และสังเกตว่าไม้กั้นยกตอนไหน")


if __name__ == "__main__":
    main()
