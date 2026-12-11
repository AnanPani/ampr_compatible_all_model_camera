"""
ANPR Server Launcher
====================
เปิดเว็บแอป ANPR แบบ "กดครั้งเดียวแล้วจบ" — แทนการเรียก uvicorn ตรง ๆ ใน .bat

ทำอะไรให้:
  1) ถ้าระบบนี้ทำงานอยู่แล้ว (มี /healthz ตอบ) → เปิดเบราว์เซอร์ไปที่ตัวที่รันอยู่เลย
     ไม่สตาร์ทซ้ำ (กันเคสดับเบิลคลิก 2 ครั้ง แล้วเจอ error)
  2) ตรวจพอร์ตก่อนเปิดจริง — ถ้า 8000 ใช้งานไม่ได้ (Windows สงวนพอร์ตให้ Hyper-V/WSL/Docker,
     มีโปรแกรมอื่นถืออยู่, หรือโปรแกรมความปลอดภัยบล็อก) จะ **หาพอร์ตถัดไปที่ว่างให้อัตโนมัติ**
     และบอกเหตุผลเป็นภาษาไทย พร้อมคำสั่งไว้ตรวจสอบ
  3) รอจน server พร้อม แล้วเปิด Chrome/Edge โหมด kiosk-printing เอง
  4) ถ้า uvicorn ออกด้วย error จะแปลเป็นคำแนะนำที่อ่านรู้เรื่อง

วิธีใช้:
    py -3 start_server.py                 # พอร์ต 8000 (หรือพอร์ตถัดไปที่ว่าง) + เปิดเบราว์เซอร์
    py -3 start_server.py --port 8010     # เริ่มที่พอร์ตที่กำหนด
    py -3 start_server.py --no-browser    # ไม่เปิดเบราว์เซอร์ (ใช้ตอนรันเป็น service/ทดสอบ)
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
HOST = "0.0.0.0"
DEFAULT_PORTS = (8000, 8008, 8080, 8888, 8010, 9000, 9090)
HEALTH_PATH = "/healthz"

# Windows ที่ locale ไม่ใช่ UTF-8 (หรือตอน stdout ถูก pipe) จะพิมพ์ข้อความไทยไม่ได้ →
# บังคับเป็น UTF-8 แบบแทนอักขระที่ encode ไม่ได้ (กันแอปตายเพราะ log ภาษาไทย)
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass

# Windows error codes ที่เจอบ่อยตอน bind
WSAEACCES = 10013   # "forbidden by its access permissions" — พอร์ตถูกสงวน/ถูกบล็อก
WSAEADDRINUSE = 10048  # มีโปรแกรมอื่นใช้พอร์ตนี้อยู่

# สี (ปิดอัตโนมัติถ้า console ไม่รองรับ)
_NO_COLOR = os.getenv("NO_COLOR") is not None


def _c(text: str, code: str) -> str:
    if _NO_COLOR:
        return text
    return f"\033[{code}m{text}\033[0m"


def info(msg: str) -> None:
    print(_c("[INFO] ", "36") + msg, flush=True)


def warn(msg: str) -> None:
    print(_c("[WARN] ", "33") + msg, flush=True)


def error(msg: str) -> None:
    print(_c("[ERROR] ", "31") + msg, flush=True)


# ====================================================================
# พอร์ต
# ====================================================================
def health_ok(port: int, timeout: float = 0.7) -> bool:
    """True ถ้ามีระบบนี้ (ANPR) ตอบ /healthz อยู่ที่พอร์ตนี้"""
    url = f"http://127.0.0.1:{port}{HEALTH_PATH}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            if getattr(r, "status", 200) != 200:
                return False
            data = json.loads(r.read().decode("utf-8", "replace"))
            return isinstance(data, dict) and data.get("status") == "ok"
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return False


def port_owner(port: int) -> tuple[int, str] | None:
    """คืน (pid, ชื่อโปรเซส) ของโปรแกรมที่กำลัง LISTEN พอร์ตนี้อยู่ — ใช้ netstat/tasklist
    (ไม่ต้อง admin) เพื่อบอกผู้ใช้ว่า "ใครถือพอร์ตนี้" เช่น VMS ของกล้อง
    """
    import re
    import subprocess

    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True, text=True, timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except Exception:  # noqa: BLE001
        return None

    pids: set[int] = set()
    pattern = re.compile(rf":{port}\s+\S+\s+LISTENING\s+(\d+)\s*$")
    for line in out.splitlines():
        m = pattern.search(line.rstrip())
        if m:
            pids.add(int(m.group(1)))

    for pid in pids:
        if pid <= 0:
            continue
        try:
            t = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout.strip()
            name = t.split('","')[0].strip('"') if t.startswith('"') else t.split()[0]
            return pid, (name or "?")
        except Exception:  # noqa: BLE001
            return pid, "?"
    return None


def port_status(port: int) -> tuple[str, str]:
    """คืน (สถานะ, คำอธิบาย) — สถานะ: running | free | busy | blocked | error

    ทดสอบทั้ง bind และ listen เพราะโปรแกรมความปลอดภัย/VPN บางตัวปล่อยให้ bind ผ่าน
    แต่บล็อกตอน listen (ผลคือ uvicorn start ไม่ขึ้นเหมือนกัน)
    """
    if health_ok(port):
        return "running", "ระบบ ANPR ทำงานอยู่แล้วที่พอร์ตนี้"

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((HOST, port))
        s.listen(1)
        return "free", ""
    except OSError as e:
        winerr = getattr(e, "winerror", None)
        code = winerr if winerr is not None else e.errno

        # ถ้ารู้ว่าใครถือพอร์ตอยู่ บอกชื่อโปรแกรมไปเลย (เคสจริง: VMS ของกล้องจับ 8000)
        owner = port_owner(port)
        if owner:
            pid, name = owner
            return "busy", f"มีโปรแกรมอื่นใช้พอร์ตนี้อยู่ — {name} (pid {pid})"

        if code == WSAEADDRINUSE:
            return "busy", "มีโปรแกรมอื่นใช้พอร์ตนี้อยู่"
        if code == WSAEACCES:
            return "blocked", ("Windows หรือโปรแกรมความปลอดภัย/VPN สงวนหรือบล็อกพอร์ตนี้ "
                               "(ไม่ใช่ปัญหาวงเครือข่าย — เป็นการบล็อกในเครื่องนี้เอง)")
        return "error", f"{e}"
    finally:
        s.close()


def pick_port(start_port: int | None) -> tuple[int, list[tuple[int, str, str]]]:
    """หาพอร์ตว่าง — คืน (พอร์ตที่ใช้ได้, รายการผลตรวจทั้งหมด)"""
    ports: list[int] = []
    if start_port:
        ports.append(start_port)
    for p in DEFAULT_PORTS:
        if p not in ports:
            ports.append(p)

    report: list[tuple[int, str, str]] = []
    for p in ports:
        status, reason = port_status(p)
        report.append((p, status, reason))
        if status == "running":
            return p, report          # มีตัวรันอยู่แล้ว — ใช้ตัวเดิม
        if status == "free":
            return p, report
    return -1, report


def diagnose_hint(port: int) -> None:
    print()
    print("   หมายเหตุ: พอร์ต 'ถูกบล็อก' (WinError 10013) เป็นการบล็อกในเครื่องนี้เอง —")
    print("   switch/router/VLAN ไม่ทำให้ bind ล้มเหลว สาเหตุที่เป็นไปได้:")
    print("     1) Windows สงวนพอร์ตไว้ (Hyper-V/WSL/Docker/ICS/WinNAT) → ดู excluded ranges")
    print("     2) มีโปรแกรม/บริการอื่นถือพอร์ตอยู่ (โดยเฉพาะแบบ exclusive)")
    print("     3) antivirus / VPN / endpoint security (เช่น AnyConnect, FortiClient,")
    print("        Zscaler, ESET, Kaspersky) บล็อกการเปิดพอร์ต")
    print()
    print("   ตรวจสอบต่อ (ไม่ต้องใช้สิทธิ์ admin):")
    print(f"     netstat -ano | findstr :{port}")
    print("     netsh interface ipv4 show excludedportrange protocol=tcp")
    print("     netsh int ipv4 show dynamicport tcp")
    print("   (หรือรัน diagnose-port.bat เพื่อเก็บข้อมูลทั้งหมดเป็นไฟล์เดียว)")
    print()
    print("   ทางแก้ที่ต้นเหตุ (ต้องรัน PowerShell แบบ administrator):")
    print("     net stop winnat & net start winnat      (คืนพอร์ตที่ค้างอยู่)")
    print("   หรือใช้พอร์ตอื่นถาวร: ตั้ง env ANPR_PORT=8008 (launcher จะจำพอร์ตนี้ทุกครั้ง)")
    print("   แล้วอัปเดต Push URL ในหน้าเว็บกล้อง + เปิดพอร์ตนั้นใน Windows Firewall")


# ====================================================================
# เบราว์เซอร์ kiosk
# ====================================================================
def find_browser() -> str | None:
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for path in candidates:
        if Path(path).exists():
            return path
    return None


def open_kiosk(url: str) -> None:
    browser = find_browser()
    if not browser:
        warn("ไม่พบ Chrome/Edge — เปิดเบราว์เซอร์เองที่ " + url)
        return
    profile = Path(os.getenv("LOCALAPPDATA", str(BASE_DIR))) / "ANPR-Kiosk"
    try:
        subprocess.Popen(
            [
                browser,
                f"--user-data-dir={profile}",
                "--kiosk-printing",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-features=PrintCompositorLPAC",
                url,
            ],
            close_fds=True,
        )
    except OSError as e:
        warn(f"เปิดเบราว์เซอร์ไม่สำเร็จ ({e}) — เปิดเองที่ {url}")


def open_browser_when_ready(port: int, timeout: float = 60.0) -> None:
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + timeout
    while time.time() < deadline:
        if health_ok(port):
            info("server พร้อมแล้ว — เปิดเบราว์เซอร์ " + url)
            open_kiosk(url)
            return
        time.sleep(0.7)
    warn(f"รอ server ไม่ครบ {timeout:.0f} วิ — เปิดเบราว์เซอร์ไปก่อนที่ {url}")
    open_kiosk(url)


# ====================================================================
# ตรวจ dependencies ก่อน (กัน error อ่านไม่รู้เรื่อง)
# ====================================================================
REQUIRED_MODULES = {
    "fastapi": "fastapi",
    "uvicorn": "uvicorn",
    "sqlalchemy": "sqlalchemy",
    "jinja2": "jinja2",
    "requests": "requests",
    "multipart": "python-multipart",
    "jwt": "PyJWT",
    "bcrypt": "bcrypt",
    "openpyxl": "openpyxl",
}


def check_dependencies() -> bool:
    missing = []
    for module, pip_name in REQUIRED_MODULES.items():
        try:
            __import__(module)
        except ImportError:
            missing.append(pip_name)
    if not missing:
        return True
    error("ยังไม่ได้ติดตั้งไลบรารีที่จำเป็น: " + ", ".join(missing))
    print(f"   แก้โดยรัน:  {Path(sys.executable).name} -m pip install -r requirements.txt")
    return False


# ====================================================================
def main(argv: list[str] | None = None) -> int:
    # พอร์ตเริ่มต้น: --port > env ANPR_PORT > 8000
    _env_port = (os.getenv("ANPR_PORT") or "").strip()
    _env_port_num = int(_env_port) if _env_port.isdigit() else None

    parser = argparse.ArgumentParser(description="ANPR server launcher")
    parser.add_argument("--port", type=int, default=_env_port_num,
                        help="พอร์ตเริ่มต้น (default: env ANPR_PORT หรือ 8000)")
    parser.add_argument("--host", default=HOST, help="bind address (default 0.0.0.0)")
    parser.add_argument("--no-browser", action="store_true", help="ไม่เปิดเบราว์เซอร์")
    args = parser.parse_args(argv)

    os.chdir(BASE_DIR)
    print("=" * 68)
    print("  ANPR Command Center — ตัวเปิดระบบ")
    print("=" * 68)

    if not check_dependencies():
        return 2

    start = args.port if args.port else DEFAULT_PORTS[0]
    port, report = pick_port(start)
    if port < 0:
        error(f"ไม่มีพอร์ตว่างให้ใช้เลย (ลองแล้ว {', '.join(str(p) for p, _, _ in report)})")
        for p, status, reason in report:
            print(f"   - พอร์ต {p}: {status} {('— ' + reason) if reason else ''}")
        diagnose_hint(start)
        return 3

    url = f"http://127.0.0.1:{port}"
    chosen_status = report[-1][1]
    failed = [(p, s, r) for p, s, r in report[:-1]]

    # ---- มีตัวรันอยู่แล้ว → เปิดเบราว์เซอร์แล้วจบ (ไม่สตาร์ทซ้ำ) ----
    if chosen_status == "running":
        for p, s, r in failed:
            print(f"   - พอร์ต {p}: {s}{(' — ' + r) if r else ''}")
        info(f"ระบบ ANPR ทำงานอยู่แล้วที่พอร์ต {port} — ไม่เปิดซ้ำ")
        if not args.no_browser:
            open_kiosk(url)
        return 0

    # ---- ใช้พอร์ตที่ว่าง (อาจไม่ใช่พอร์ตเริ่มต้น) ----
    if failed:
        for p, s, r in failed:
            print(f"   - พอร์ต {p}: {s}{(' — ' + r) if r else ''}")
        if port != start:
            warn(f"พอร์ต {start} ใช้งานไม่ได้ — เลือกพอร์ต {port} ให้อัตโนมัติ ({url})")
            print()
            print(f"   ⚠ กล้องที่ตั้ง Push URL ไว้ที่ :{start} ต้องเปลี่ยนเป็น :{port} ด้วย")
            print("     (หน้า Settings → ที่อยู่ Server + ในการ์ดกล้องแต่ละตัว)")
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    # ให้แอปรู้ว่าจริง ๆ รันพอร์ตไหน (ใช้เป็นค่าเริ่มต้นของ "ที่อยู่ Server" ในหน้า Settings)
    env["ANPR_RUNTIME_PORT"] = str(port)

    print()
    info(f"เปิด server ที่  http://{args.host}:{port}   (ในเครื่อง: {url})")
    print("   ปิดหน้าต่างนี้ = หยุด server")
    print("-" * 68)

    if not args.no_browser:
        threading.Thread(target=open_browser_when_ready, args=(port,), daemon=True).start()

    cmd = [sys.executable, "-m", "uvicorn", "app.main:app",
           "--host", args.host, "--port", str(port)]
    try:
        code = subprocess.call(cmd, env=env)
    except KeyboardInterrupt:
        info("หยุด server ตามคำสั่งผู้ใช้")
        return 0
    except FileNotFoundError:
        error("เรียก uvicorn ไม่ได้ — ตรวจว่าได้ติดตั้งไลบรารีแล้วหรือยัง "
              "(pip install -r requirements.txt)")
        return 2

    if code == 0:
        info("server หยุดทำงานแล้ว")
        return 0

    # uvicorn ออกด้วย error — แปลเป็นคำแนะนำ
    error(f"server หยุดด้วยรหัส {code}")
    print("   สาเหตุที่พบบ่อย:")
    print("   - พอร์ตถูกโปรแกรมอื่นแย่งไปหลังตรวจ (ลองรันซ้ำอีกครั้ง)")
    print("   - มี instance เก่าค้างอยู่ (ปิดหน้าต่าง 'ANPR Server' เก่า หรือ "
          f"รัน: netstat -ano | findstr :{port})")
    diagnose_hint(port)
    return code


if __name__ == "__main__":
    sys.exit(main())
