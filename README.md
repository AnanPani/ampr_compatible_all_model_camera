# ระบบ ANPR หลายยี่ห้อ (Dahua / Excelsoo / Hikvision) — v2.1

ระบบจัดการกล้องอ่านป้ายทะเบียน + ไม้กั้น + ระบบจอดรถ/สมาชิก/เก็บเงิน ครบในเว็บเดียว
**รองรับกล้อง 3 ยี่ห้อในโค้ดชุดเดียว** — เลือกยี่ห้อได้จากหน้า Settings ของ admin
โดยไม่ต้องแก้โค้ดหรือรีสตาร์ท server

| ยี่ห้อ | โปรโตคอลรับผลอ่านป้าย | เปิดไม้กั้น | นำทะเบียนขึ้นกล้อง (IPC) |
|---|---|---|---|
| **Dahua ITC** (ITC4xx/ITC2xx) | ITSAPI — JSON POST `/NotificationInfo/TollgateInfo` | CGI `trafficSnap.cgi?action=openStrobe` + ฟิลด์ `OpenStrobe` ใน reply | `TrafficRedList` (`recordUpdater.cgi` / `recordFinder.cgi`) |
| **Excelsoo X83E** (EXTC720A) | Open API Mode 5 — form POST `/excelsoo/push` | `gpio_data io1=on` ฝังใน response ของ push | `whitelist_data` ใน response ของ heartbeat |
| **Hikvision DS-TMC200-E1** | ISAPI — multipart XML POST `/hikvision/event/<camera_key>` | ISAPI `PUT /ISAPI/ITC/Entrance/barrierGateCtrl` | ISAPI `VCL` (`PUT`/`DELETE /ISAPI/ITC/Entrance/VCL`) |

> คู่มือละเอียด (แผนผังไฟล์, วิธีสลับยี่ห้อ, ตั้งค่ากล้องแต่ละรุ่น, แก้ปัญหา) → **[MULTI_VENDOR.md](MULTI_VENDOR.md)**

---

## ติดตั้ง

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

หรือดับเบิลคลิก `start-server.bat` (เปิด server + Chrome kiosk-print)
ตัว .bat จะเรียก [start_server.py](start_server.py) ซึ่งจะตรวจพอร์ตให้ก่อน, กันเปิดซ้ำ
และเปิดเบราว์เซอร์ให้เอง

ครั้งแรก ระบบจะสร้างฐานข้อมูล + admin + camera config ตัวอย่างให้อัตโนมัติ
เปิดเว็บที่ <http://localhost:8000> → หน้า `/admin` สำหรับผู้ดูแลระบบ (`admin` / `admin123`)

## แก้ปัญหา: เปิดเว็บแอปไม่ได้ / พอร์ต 8000 ถูกบล็อก

ถ้าเห็น error แบบนี้ตอนสตาร์ท:

```
ERROR: [Errno 13] error while attempting to bind on address ('0.0.0.0', 8000):
an attempt was made to access a socket in a way forbidden by its access permissions
```

แปลว่า **Windows ไม่ให้โปรแกรมจองพอร์ต 8000** (ไม่ใช่โค้ดแอปพัง) สาเหตุที่พบบ่อย:

- Windows สงวนพอร์ตช่วงนั้นไว้ให้ **Hyper-V / WSL / Docker** (ดูด้วย
  `netsh interface ipv4 show excludedportrange protocol=tcp`)
- มี **โปรแกรมอื่นถือพอร์ตอยู่** (ดูด้วย `netstat -ano | findstr :8000`)
- **โปรแกรมความปลอดภัย/antivirus** บล็อกการ bind พอร์ต

**วิธีที่แนะนำ: ใช้ `start-server.bat` ตามปกติ** — [start_server.py](start_server.py)
จะตรวจพอร์ตก่อน ถ้า 8000 ใช้ไม่ได้จะเลือกพอร์ตถัดไป (8008, 8080, 8888, …) ให้อัตโนมัติ
พร้อมบอกเหตุผลและ URL ที่เปิดจริง (จะเตือนด้วยว่าต้องแก้ Push URL ของกล้องตามพอร์ตใหม่)

ทางเลือกอื่น:

```bash
py -3 start_server.py --port 8010     # เริ่มที่พอร์ตที่กำหนด (ถ้าไม่ว่างก็ไล่ต่อ)
py -3 start_server.py --no-browser    # ไม่เปิดเบราว์เซอร์ (รันเป็น service/ทดสอบ)
```

แก้ที่ต้นเหตุ (ต้องใช้ PowerShell แบบ administrator):

```powershell
net stop winnat; net start winnat     # คืนพอร์ตที่ Hyper-V/WSL ค้างจองไว้
```

ถ้ายังไม่หาย แนะนำให้ใช้พอร์ตอื่นตามที่ launcher เลือกให้ (หรือระบุเองด้วย `--port`)
— อย่าใช้คำสั่ง `netsh ... add excludedportrange` กับพอร์ตที่แอปต้องใช้ เพราะช่วงที่ถูก
"exclude" อาจทำให้แอปเอง bind ไม่ได้ด้วย

> หมายเหตุ: ระบบนี้ตั้งค่า Push URL ของกล้องจาก "ที่อยู่ Server" ในหน้า Settings
> (ถ้ายังไม่เคยตั้ง จะใช้พอร์ตที่ server รันจริงให้อัตโนมัติ) — ถ้าเปลี่ยนพอร์ต
> อย่าลืมแก้ URL ในหน้าเว็บกล้องแต่ละตัวด้วย

## วินิจฉัยพอร์ตที่ถูกบล็อก (WinError 10013)

ถ้า launcher ขึ้นว่า `พอร์ต 8000: blocked` แปลว่า **Windows ในเครื่องนั้นปฏิเสธการเปิดพอร์ต**
— ไม่ใช่วงเครือข่าย (switch/router/VLAN ไม่ทำให้ `bind()` ล้มเหลว) แต่เป็น "ซอฟต์แวร์ในเครื่อง"
ได้แก่

- **Windows สงวนพอร์ต** (excluded port range) — ไม่จำเป็นต้องมี Hyper-V/Docker ก็ได้:
  ICS/WinNAT, WSL ที่เคยติดตั้ง, หรือ image ขององค์กรที่ตั้ง reserve ไว้
- **มีโปรแกรม/บริการอื่นถือพอร์ต** (โดยเฉพาะแบบ exclusive)
- **antivirus / VPN / endpoint security** ที่ติดตั้ง network filter driver
  (เช่น AnyConnect, FortiClient, Zscaler, Tailscale, ESET, Kaspersky) — ตัวนี้คือ
  "network software" ที่บล็อกได้จริง แต่เป็นการบล็อกในเครื่อง ไม่ใช่ที่ router

### เก็บข้อมูลวินิจฉัย

ดับเบิลคลิก **[diagnose-port.bat](diagnose-port.bat)** (ไม่ต้องใช้สิทธิ์ admin)
จะได้ไฟล์ `port-diagnose-<เวลา>.txt` ที่มี:

- ช่วงพอร์ตที่ Windows สงวนไว้ + dynamic port range
- โปรเซสที่ถือพอร์ตอยู่
- ผลทดสอบ bind + listen ของพอร์ตนั้น (FREE / IN USE / BLOCKED)
- firewall profile, รายชื่อ antivirus, network filter bindings (VPN จะโผล่ที่นี่), IP ของเครื่อง

อ่านผล:

| ผล | ความหมาย | ทางแก้ |
|---|---|---|
| `FREE` | ใช้พอร์ตได้ | ถ้ายังไม่ทำงาน ให้ไปดู firewall/URL ของกล้อง |
| `IN USE (10048)` | มีโปรเซสอื่นถืออยู่ | ปิดโปรเซสนั้น หรือใช้พอร์ตอื่น |
| `BLOCKED (10013)` | ถูกสงวน/ถูกบล็อกในเครื่อง | `net stop winnat & net start winnat` (admin) หรือใช้พอร์ตอื่นถาวร |

### ใช้พอร์ตอื่นแบบถาวร (แนะนำเมื่อ 8000 ถูกบล็อก)

```bat
set ANPR_PORT=8008
start-server.bat
```

หรือตั้งเป็น Environment Variable ของ Windows (`ANPR_PORT=8008`) แล้วรีสตาร์ท
จากนั้น **แก้ Push URL ในหน้าเว็บกล้องเป็นพอร์ตนั้น** และ **เปิดพอร์ตนั้นใน Windows Firewall**
(ใช้ [open-firewall.bat](open-firewall.bat) 8008)

> ⚠ การเปิด firewall ไม่ช่วยแก้ error 10013 — เป็นคนละเรื่องกัน:
> 10013 คือ "เปิดพอร์ตในเครื่องไม่ได้" ส่วน firewall คือ "เปิดได้แต่กล้องยิงเข้ามาไม่ถึง"
> ถ้าเจอทั้งสองอย่างต้องแก้ทั้งคู่

### เคสจริง: พอร์ต 8000 ถูก "VMS ของกล้อง" ยึดอยู่

เครื่องหน้างานที่ลง VMS/NVR software (เช่น `VMS_SMC`, SmartPSS, DSS) มักจับพอร์ต
**8000 / 8443 / 9000** ไว้แล้ว ทำให้ ANPR เปิด 8000 ไม่ได้ (WinError 10013) ทั้งที่ไม่มี
Hyper-V/Docker/antivirus เลย — launcher เวอร์ชันใหม่จะบอกชื่อโปรแกรมที่ยึดพอร์ตให้:

```
- พอร์ต 8000: busy — มีโปรแกรมอื่นใช้พอร์ตนี้อยู่ — VMS_SMC (pid 34268)
```

**วิธีที่ถูกคือ "ไม่ไปแย่ง 8000"** เพราะ VMS เป็นระบบกล้องของลูกค้า ให้ ANPR ใช้พอร์ตอื่นถาวร
(เช่น 8008) แล้วชี้กล้องมาที่พอร์ตนั้น — อย่าปิด VMS เพื่อให้ ANPR ได้ 8000

> หมายเหตุ: กล้อง Dahua ตั้ง server สำหรับ ITSAPI push ได้ชุดเดียว — ถ้า VMS ต้องรับ
> event จากกล้องตัวเดียวกันด้วย ต้องเลือกว่าจะให้ใครรับ ITSAPI (อีกฝ่ายใช้ RTSP/ดึงภาพได้)
> หรือให้ผู้ดูแล VMS เป็นคนต่อ ANPR เพิ่ม

## ติดตั้งที่หน้างาน: 5 จุดที่ต้องตรวจ (สำคัญ)

> ระบบนี้ค่าเริ่มต้นเป็นยี่ห้อ **Hikvision** — ถ้าหน้างานใช้ Dahua/Excelsoo ต้องเปลี่ยนก่อน
> ไม่งั้น event จากกล้องจะถูกปฏิเสธ (404) และจะ "ไม่มีทะเบียนเข้ามา" ทั้งที่ภาพสดขึ้นปกติ

1. **Settings → 🧩 ชุดอุปกรณ์ → Model ตรวจจับ** = ยี่ห้อกล้องจริง (Dahua ITC /
   Excelsoo X83E / Hikvision DS-TMC200-E1) แล้วกดบันทึก
2. **Push URL + พอร์ตในหน้าเว็บกล้อง** ต้องตรงกับที่หน้า Settings แสดง
   (เปิดเว็บผ่าน `localhost` ระบบจะใช้ IP ในวง LAN ให้เอง — กล้องเรียก `127.0.0.1` ไม่ได้)
3. **Windows Firewall** อนุญาต inbound TCP ของพอร์ตที่รัน (เช่น 8000/8008)
4. **กล้องกับ server ต้อง ping ถึงกัน** และอยู่ VLAN/วงเดียวกัน
5. **Settings → 📡 ตรวจสอบการรับ event (Push)** กด "ตรวจสอบตอนนี้" — ต้องเห็น
   "push ล่าสุด … วินาทีที่แล้ว" และ "ทะเบียนล่าสุด" ของกล้องที่วิ่งผ่าน
   - ขึ้น "ยังไม่เคยได้รับ push" → ปัญหาอยู่ที่เครือข่าย/URL/พอร์ต/ไฟร์วอลล์ (ข้อ 2–4)
   - ขึ้น "ถูกปฏิเสธ N ครั้ง" → ยี่ห้อใน Settings ไม่ตรงกับกล้อง (ข้อ 1)

ตอนสตาร์ท server ระบบจะพิมพ์ URL ที่กล้องต้องยิงเข้ามาของทุกตัวลง console ให้คัดลอกไปตั้งได้เลย
และถ้ายังไม่เคยเลือกยี่ห้อ จะมีข้อความเตือนใน log ด้วย

## เปิดพอร์ต Windows Firewall (กล้องยิง event เข้ามาไม่ได้)

**อาการเข้าเคสนี้:** ภาพสด/ปุ่ม snapshot ขึ้นปกติ แต่รถวิ่งแล้ว **ไม่มีทะเบียนเลย**
เพราะการดึงภาพเป็นการเชื่อมต่อ *ออก* จาก server (ไม่ติด firewall) แต่การที่กล้อง **POST event เข้า**
server เป็น inbound ซึ่ง Windows Firewall บล็อกไว้โดยค่าเริ่มต้น

### วิธีที่เร็วที่สุด (มีสคริปต์ให้)

ดับเบิลคลิก **[open-firewall.bat](open-firewall.bat)** → กด Yes ที่หน้าต่าง UAC
สคริปต์จะเปิด TCP **8000 และ 8008** ให้เฉพาะเครื่องในวง LAN (LocalSubnet)

```bat
open-firewall.bat            :: เปิด 8000 + 8008
open-firewall.bat 8010       :: เปิดพอร์ตที่กำหนด
open-firewall.bat remove     :: ลบกฎที่สร้างไว้
```

### วิธีผ่านหน้าต่าง Windows (GUI)

1. กด `Win + R` → พิมพ์ `wf.msc` → Enter
2. เลือก **Inbound Rules** → คลิกขวา → **New Rule…**
3. เลือก **Port** → Next → **TCP** → *Specific local ports* = พอร์ตที่รันจริง (เช่น `8000`)
4. **Allow the connection** → Next → ติ๊ก **Domain** + **Private** (ไม่ต้องเปิด Public) → Next
5. ตั้งชื่อ เช่น `ANPR Server TCP 8000` → Finish
6. ถ้ารันหลายพอร์ต (เช่นระบบ fallback ไป 8008) ให้ทำซ้ำ หรือใส่ `8000,8008` ในช่อง ports

### วิธีผ่าน PowerShell (Run as Administrator)

```powershell
New-NetFirewallRule -DisplayName "ANPR Server TCP 8000" -Direction Inbound `
  -Protocol TCP -LocalPort 8000 -Action Allow -Profile Domain,Private `
  -RemoteAddress LocalSubnet
```

### ตรวจสอบว่าเปิดถูกจริง

- จาก **เครื่องอื่นในวง LAN** (ไม่ใช่เครื่อง server) เปิดเบราว์เซอร์:
  `http://<IP-ของ-server>:<พอร์ต>/healthz` → ต้องเห็น `{"status":"ok",...}`
- หรือ PowerShell: `Test-NetConnection <IP-ของ-server> -Port 8000` → ต้องได้
  `TcpTestSucceeded : True`
- ถ้ายังไม่ผ่าน ให้ทดสอบชั่วคราวโดยปิด firewall เฉพาะ Private profile 1 นาที
  (`Set-NetFirewallProfile -Profile Private -Enabled False` แล้วเปิดกลับเป็น `True`)
  — ถ้าปิดแล้วทะเบียนเข้า = ยืนยันว่าเป็น firewall แน่นอน

### ข้อควรระวังที่ทำให้ "เปิดแล้วยังไม่ผ่าน"

- เปิดผิดพอร์ต — ต้องตรงกับ `Uvicorn running on http://0.0.0.0:<port>` ใน console
  (ถ้า 8000 ถูกใช้ ระบบจะขยับไป 8008/8080 อัตโนมัติ)
- เครือข่ายถูกตั้งเป็น **Public** — กฎที่ตั้งไว้เฉพาะ Private จะไม่ทำงาน
  (เปลี่ยนเป็น Private หรือเพิ่ม Public ในกฎ)
- มี **antivirus/firewall ของ third-party** (Kaspersky, ESET, 360 ฯลฯ) แยกจาก Windows
  ต้องไปอนุญาตที่โปรแกรมนั้นด้วย
- ตั้ง URL ในกล้องเป็น `127.0.0.1` — ต้องเป็น **IP ในวง LAN ของเครื่อง server**
  (หน้า Settings แสดง IP ให้แล้ว)

## ตั้งค่าครั้งแรก (4 ขั้น)

1. เข้า `/admin` → ล็อกอิน `admin` / `admin123`
2. ไปที่ **⚙️ ตั้งค่า → 🧩 ชุดอุปกรณ์ (ยี่ห้อกล้อง)** เลือก:
   - **Model ตรวจจับ** — Dahua ITC / Excelsoo X83E / Hikvision DS-TMC200-E1
   - **ไม้กั้น** — เปิด/ปิดการสั่งเปิดไม้กั้นผ่านกล้อง
   - **นำทะเบียนขึ้น IPC** — เปิด/ปิดการ sync ทะเบียน VIP/Member ขึ้นไปเก็บในกล้อง
3. กรอก **ที่อยู่ Server (สำหรับ Push)** เป็น IP จริงของเครื่องนี้ในวง LAN (ไม่ใช่ `localhost`)
4. ใน **ตั้งค่ากล้อง** กรอก IP/รหัสผ่านของกล้องแต่ละตัว → คัดลอก **Push URL** ที่ระบบสร้างให้
   ไปวางในหน้าเว็บกล้อง (ขั้นตอนของแต่ละยี่ห้ออยู่ในหน้าเดียวกัน) → กด **🔌 ทดสอบเชื่อมต่อ**

> การเปลี่ยนยี่ห้อมีผลทันทีกับทุกกล้อง — handler ของยี่ห้ออื่นจะตอบ 200 เปล่า ๆ (ไม่ประมวลผล)
> กันกล้องตัวเก่าที่ยังตั้งค่าไว้ยิงเข้ามาปนกัน

## สิ่งที่ระบบทำ

- 🎥 รับผลอ่านป้ายจากกล้อง (push) → บันทึก event + snapshot + ภาพป้าย + broadcast WebSocket
- 🚧 ตัดสินใจเปิดไม้กั้นจาก allow/block list, เวลาทำการลานจอด, สถานะสมาชิก/ค้างชำระ
  — **ขาออกเปิดอัตโนมัติเฉพาะ VIP/Member ที่ไม่ค้างชำระ** รถที่ต้องจ่ายค่าจอด (visitor/unknown/
  blocked/ค้างชำระ) ต้องให้แคชเชียร์กด "เก็บเงิน" ก่อน ไม้กั้นจึงเปิด (กันรถออกฟรี)
- 📥 นำทะเบียน VIP + Member ที่จ่ายแล้วขึ้นไปเก็บในตัวกล้อง (กล้องเปิดเองได้ทันที = 0 round-trip)
- 🚗 ระบบจอดรถ: จับคู่ขาเข้า–ขาออก, คิดค่าจอดตามกฎ, ตราประทับ/ส่วนลด, กะพนักงาน, ใบเสร็จ 2 ท่อน
- 👥 สมาชิก/ผู้พักอาศัย, การชำระรายเดือน, ระงับสิทธิ์, รายงานค้างชำระ
- 🪪 แตะบัตร RFID (ZKTeco CR20E) เลนมอเตอร์ไซค์ + กรอกทะเบียนมือ
- 💡 ป้าย LED ในตัวกล้อง (เฉพาะ Hikvision) — ข้อความตามสถานการณ์ + watchdog ดึงกลับ Idle
- 🔐 Login admin/พนักงาน (JWT + bcrypt), Export/Import Excel, Backup/Restore DB, Archive

## โครงสร้างไฟล์ (สรุป)

```
app/
├── main.py                  # mount router ของทั้ง 3 ยี่ห้อ + background loops
├── config.py                # seed cameras (model ตามยี่ห้อเริ่มต้น)
├── models.py                # User, CameraConfig, AnprEvent, PlateList, Member, ...
├── services/
│   ├── camera_vendor.py     # ★ จุดเดียวที่ตัดสินใจว่ายี่ห้อไหน/ไม้กั้น/IPC เปิดไหม
│   ├── anpr_listener.py     # dispatcher กลาง (ไม่รู้จักยี่ห้อ)
│   ├── dahua_its.py         # Dahua client (snapshot/barrier/ping/diagnose)
│   ├── excelsoo.py          # Excelsoo client (push-only + pending-open queue)
│   ├── hikvision.py         # Hikvision ISAPI client
│   ├── dahua_trust_list.py      # TrafficRedList sync
│   ├── excelsoo_trust_list.py   # whitelist_data queue
│   ├── hikvision_trust_list.py  # VCL sync
│   ├── hikvision_led.py     # ป้าย LED (เฉพาะ Hikvision)
│   └── plate_match.py, membership.py, pricing.py, ...
├── routers/
│   ├── dahua_push.py        # /NotificationInfo/*
│   ├── excelsoo_push.py     # /excelsoo/push + catch-all ทุก path
│   ├── hikvision_push.py    # /hikvision/event[/<camera_key>]
│   ├── cameras.py           # snapshot / barrier / config CRUD / trust-list / LED test
│   ├── settings.py          # ★ /api/settings/device (ยี่ห้อ + สวิตช์)
│   └── cashier.py, members.py, payments.py, parking.py, ...
├── templates/               # index / settings / login / admin
└── static/                  # app.js / settings.js / style.css
```

## API ที่เพิ่ม/เปลี่ยนจากเดิม

| Method | Path | Auth | คำอธิบาย |
|---|---|---|---|
| GET | `/api/settings/device` | user | ยี่ห้อที่ใช้อยู่ + ความสามารถ + สวิตช์ไม้กั้น/IPC + รายชื่อยี่ห้อให้ dropdown |
| PUT | `/api/settings/device` | admin | บันทึก `{vendor, barrier_enabled, trust_list_enabled}` — มีผลทันที |
| POST | `/api/cameras/trust-list/sync` | admin | sync ทะเบียนตอนนี้ (วิธีตามยี่ห้อ) — คืน `vendor`, `results` |
| GET | `/api/cameras/trust-list/dump/{key}` | admin | เทียบ "ที่ควรมีในกล้อง" กับ "ที่กล้องมีจริง/ที่ push ไปแล้ว" |
| POST | `/api/cameras/card-tap` | user | แตะบัตร — Dahua/Hikvision เปิด+ถ่ายทันที, Excelsoo คิวเปิด+soft-trigger |

Push endpoints (ไม่มี auth — กล้องเรียก):

| ยี่ห้อ | Path |
|---|---|
| Dahua | `POST /NotificationInfo/TollgateInfo` (รวม `DeviceInfo`, `KeepAlive`, `*Info` อื่น) |
| Excelsoo | `POST /excelsoo/push` (หรือ path ใดก็ได้ — มี catch-all) |
| Hikvision | `POST /hikvision/event/<camera_key>` (หรือ `/hikvision/event`) |

## Environment Variables (Optional)

| ตัวแปร | Default | คำอธิบาย |
|---|---|---|
| `CAMERA_VENDOR` | `hikvision` | ยี่ห้อเริ่มต้นตอน seed DB (`dahua`/`excelsoo`/`hikvision`) — ภายหลังแก้ในหน้า Settings |
| `JWT_SECRET` | random | secret สำหรับ JWT (ตั้งเองใน production) |
| `ADMIN_USERNAME` | `admin` | username admin ครั้งแรก |
| `ADMIN_PASSWORD` | `admin123` | password admin ครั้งแรก |
| `ENTRY_CAM_IP` ... | seed values | ใช้เฉพาะตอน DB ว่าง |

## เครื่องมือช่วย (โฟลเดอร์ราก)

| ไฟล์ | ใช้ทำอะไร |
|---|---|
| `start_server.py` | ตัวเปิดระบบ (ตรวจพอร์ต/กันเปิดซ้ำ/เปิด Chrome kiosk) — `start-server.bat` เรียกตัวนี้ |
| `open-firewall.bat` | เปิดพอร์ต inbound ใน Windows Firewall ให้กล้องยิง event เข้ามาได้ (ต้อง Run as admin) |
| `probe_rtsp.py` | หา RTSP URL ของกล้อง (หรือใช้ปุ่มในหน้า Settings ก็ได้) |
| `probe_barrier.py` | ยิงคำสั่งเปิดไม้กั้น Dahua ทีละแบบ ดูว่าอันไหนใช้ได้ |
| `probe_vcl.py` | ทดสอบ ISAPI VCL ของ Hikvision (เพิ่ม/ลบ whitelist) |
| `probe_led.py`, `probe_led2.py` | ทดสอบ endpoint ป้าย LED ของ Hikvision |
| `probe_cameras.py` | เช็ค ISAPI deviceInfo + IO outputs ของกล้อง Hikvision |
| `_tools/smoke_vendor.py` | ทดสอบ API ครบทั้ง 3 ยี่ห้อ (ต้องมี server รันอยู่) |
| `_tools/smoke_push_e2e.py` | ทดสอบ push จริงของ Dahua (JSON) + Hikvision (XML/multipart) |
| `_tools/ui_check.py` | เปิด Chrome ตรวจหน้า Settings อัตโนมัติ + ถ่าย screenshot (ต้อง `pip install playwright` — ใช้เฉพาะตอนพัฒนา) |

> ภาพหน้าจอตัวอย่าง: [`docs/settings-hikvision.png`](docs/settings-hikvision.png),
> [`docs/settings-dahua.png`](docs/settings-dahua.png), [`docs/dashboard.png`](docs/dashboard.png)

## ความปลอดภัย

- รหัสผ่าน hash ด้วย bcrypt, JWT มีวันหมดอายุ
- endpoint ตั้งค่า/CRUD ต้องเป็น admin; push endpoint เป็นของกล้องใน LAN
- ⚠️ ก่อน production: ตั้ง `JWT_SECRET`, เปลี่ยนรหัส admin, ใช้ HTTPS (reverse proxy),
  และจำกัด firewall ให้ push endpoint เข้าได้เฉพาะวงกลมกล้อง
