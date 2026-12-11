"""
RTSP probe — หา RTSP URL/path ที่ใช้ได้ของกล้อง (Excelsoo X83E ฯลฯ)
====================================================================
คู่มือ Excelsoo ที่ให้มาเป็นแค่ HTTP POST Mode 5 ไม่ได้บอก path ของ RTSP
สคริปต์นี้จะลองยิง rtsp://user:pass@ip:port/<path> หลาย ๆ แบบที่กล้องตระกูลนี้
มักใช้ แล้วรายงานว่าอันไหน "เปิดได้ + ดึงเฟรมได้จริง" (เซฟตัวอย่างภาพให้ดูด้วย)

ใช้ OpenCV (cv2) ที่ติดตั้งอยู่แล้ว — ไม่ต้องมี ffmpeg ในเครื่อง

วิธีใช้:
  # อ่าน ip/user/pass จาก DB (กล้องที่ enabled) อัตโนมัติ
  python probe_rtsp.py

  # หรือระบุเอง
  python probe_rtsp.py --ip 192.168.1.108 --user admin --pass Admin@12345
  python probe_rtsp.py --ip 192.168.1.108 --user admin --pass xxx --rtsp-port 554
  python probe_rtsp.py --url "rtsp://admin:xxx@192.168.1.108:554/0"   # เทส URL เดียว

เจอ URL ที่ใช้ได้แล้ว เอามาบอกได้เลย เดี๋ยวเอาไปต่อ media server (go2rtc) ให้
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from urllib.parse import quote

# ตั้ง timeout ของ ffmpeg backend ก่อน import cv2 (กัน URL ผิดค้างนาน)
#   rtsp_transport;tcp = ใช้ TCP (เสถียรกว่า UDP), stimeout = หน่วย microsecond
os.environ.setdefault(
    "OPENCV_FFMPEG_CAPTURE_OPTIONS",
    "rtsp_transport;tcp|stimeout;4000000|max_delay;500000",
)

import cv2  # noqa: E402

# พอร์ต RTSP ที่ลอง (ส่วนใหญ่ 554)
DEFAULT_RTSP_PORTS = [554]

# path ยอดนิยมของกล้อง LPR/IP ตระกูลต่าง ๆ (Hisilicon/Dahua/Hikvision-like)
CANDIDATE_PATHS = [
    "",                                  # rtsp://ip:554   (บางรุ่นไม่ต้องมี path)
    "/",
    "/0", "/1", "/11", "/12",
    "/stream0", "/stream1", "/stream",
    "/live", "/live/0", "/live/1", "/live/ch0", "/live/ch00_0", "/live/main",
    "/live/av0", "/livestream/0",
    "/ch0", "/ch1", "/ch0_0.264", "/ch01.264",
    "/h264", "/h264/ch1/main/av_stream", "/h264/ch1/sub/av_stream",
    "/cam/realmonitor?channel=1&subtype=0",      # Dahua style
    "/Streaming/Channels/101",                    # Hikvision style
    "/media/video1", "/video1", "/video.h264",
    "/av0_0", "/av0_1",
    "/profile1", "/profile2",
    "/mpeg4", "/MediaInput/h264",
]


def build_url(ip: str, port: int, user: str, pwd: str, path: str) -> str:
    cred = ""
    if user:
        cred = f"{quote(user, safe='')}:{quote(pwd, safe='')}@"
    if path and not path.startswith("/") and not path.startswith("?"):
        path = "/" + path
    return f"rtsp://{cred}{ip}:{port}{path}"


def _try_open(url: str, result: dict):
    """เปิด RTSP + อ่าน 1 เฟรม (รันใน thread เพื่อกัน hang)"""
    cap = None
    try:
        cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
        if not cap.isOpened():
            result["status"] = "open_failed"
            return
        ok, frame = cap.read()
        if ok and frame is not None and frame.size > 0:
            result["status"] = "ok"
            result["shape"] = frame.shape
            result["frame"] = frame
        else:
            result["status"] = "opened_no_frame"
    except Exception as e:  # noqa: BLE001
        result["status"] = f"error: {e}"
    finally:
        if cap is not None:
            cap.release()


def probe(url: str, timeout: float = 7.0) -> dict:
    """ลองเปิด url ภายใน timeout — คืน dict สรุปผล"""
    result: dict = {"status": "timeout"}
    t = threading.Thread(target=_try_open, args=(url, result), daemon=True)
    t.start()
    t.join(timeout)
    return result


def _load_cameras_from_db() -> list[dict]:
    """ดึง ip/user/pass ของกล้องที่ enabled จาก DB ของระบบ (ถ้ารันในโฟลเดอร์โปรเจกต์)"""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from app.database import SessionLocal
        from app.models import CameraConfig
        with SessionLocal() as db:
            rows = db.query(CameraConfig).filter(CameraConfig.enabled == True).all()  # noqa: E712
            return [{"key": r.key, "ip": r.ip, "user": r.username, "pwd": r.password}
                    for r in rows]
    except Exception as e:  # noqa: BLE001
        print(f"(อ่านกล้องจาก DB ไม่ได้: {e})")
        return []


def run(ip: str, user: str, pwd: str, ports: list[int], label: str = "") -> str | None:
    found = None
    tried = 0
    print(f"\n=== โพรบกล้อง {label or ip} (user={user!r}) ===")
    for port in ports:
        for path in CANDIDATE_PATHS:
            url = build_url(ip, port, user, pwd, path)
            tried += 1
            shown = url.replace(quote(pwd, safe=''), "***") if pwd else url
            print(f"  [{tried:>2}] {shown:60} ", end="", flush=True)
            r = probe(url)
            if r["status"] == "ok":
                h, w = r["shape"][0], r["shape"][1]
                fname = f"probe_rtsp_{ip.replace('.', '_')}_{port}{path.replace('/', '_').replace('?', '_') or '_root'}.jpg"
                try:
                    cv2.imwrite(fname, r["frame"])
                except Exception:
                    fname = "(เซฟภาพไม่สำเร็จ)"
                print(f"✅ ใช้ได้! {w}x{h}  -> {fname}")
                if not found:
                    found = url
            else:
                print(f"✗ {r['status']}")
    return found


def main():
    ap = argparse.ArgumentParser(description="หา RTSP URL ที่ใช้ได้ของกล้อง")
    ap.add_argument("--ip")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--pass", dest="pwd", default="")
    ap.add_argument("--rtsp-port", type=int, action="append", dest="ports")
    ap.add_argument("--url", help="เทส URL เดียวตรง ๆ (ข้าม candidate)")
    args = ap.parse_args()

    ports = args.ports or DEFAULT_RTSP_PORTS

    if args.url:
        print(f"เทส URL: {args.url}")
        r = probe(args.url)
        if r["status"] == "ok":
            h, w = r["shape"][0], r["shape"][1]
            cv2.imwrite("probe_rtsp_single.jpg", r["frame"])
            print(f"✅ ใช้ได้! {w}x{h} -> probe_rtsp_single.jpg")
        else:
            print(f"✗ ใช้ไม่ได้: {r['status']}")
        return

    targets = []
    if args.ip:
        targets.append({"key": "", "ip": args.ip, "user": args.user, "pwd": args.pwd})
    else:
        targets = _load_cameras_from_db()
        if not targets:
            print("ไม่พบกล้องใน DB และไม่ได้ระบุ --ip\n"
                  "ลอง: python probe_rtsp.py --ip <IP> --user admin --pass <รหัส>")
            return

    results = {}
    for cam in targets:
        url = run(cam["ip"], cam["user"], cam["pwd"], ports, label=cam.get("key", ""))
        results[cam["ip"]] = url

    print("\n========== สรุป ==========")
    for ip, url in results.items():
        if url:
            shown = url
            print(f"  {ip}: ✅ {shown}")
        else:
            print(f"  {ip}: ✗ ไม่เจอ path ที่ใช้ได้ "
                  f"(ลองเช็คว่ากล้องเปิด RTSP ไหม / พอร์ตถูกไหม / user-pass ถูกไหม)")
    print("\nเจอ URL ที่ ✅ แล้ว ก๊อปมาบอกได้เลย เดี๋ยวเอาไปต่อ go2rtc + ฝัง player ให้")


if __name__ == "__main__":
    main()
