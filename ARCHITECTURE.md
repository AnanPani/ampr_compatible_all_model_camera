# ANPR System — Architecture (v2.1, multi-vendor)

> รายละเอียดเชิงปฏิบัติ (วิธีสลับยี่ห้อ, ตั้งค่ากล้องแต่ละรุ่น, เพิ่มยี่ห้อใหม่, ทดสอบ)
> ดูที่ **[MULTI_VENDOR.md](MULTI_VENDOR.md)** — ไฟล์นี้อธิบายภาพรวมชั้นสถาปัตยกรรม

## 1. ภาพรวม

```
┌──────────────────────────────────────────────────────────────────────┐
│ Frontend (Jinja2 + vanilla JS)                                       │
│  /            index.html + app.js      dashboard / cashier / reports │
│  /settings    settings.html + settings.js  ตั้งค่ากล้อง/ชุดอุปกรณ์/LED │
│  /admin       admin_login.html         login ผู้ดูแลระบบ              │
│  /login       login.html               login พนักงาน/แคชเชียร์        │
└───────────────────────────┬──────────────────────────────────────────┘
                            │ fetch + JWT (Bearer)  /  WebSocket /ws
┌───────────────────────────▼──────────────────────────────────────────┐
│ API layer (FastAPI, app/main.py)                                     │
│  auth · cameras · events · plates · parking · cashier · members      │
│  payments · stamps · dashboard · equipment · maintenance · archive   │
│  settings (+ /api/settings/device)                                   │
│                                                                      │
│  Push (webhook) — mount พร้อมกันทั้ง 3 ยี่ห้อ:                        │
│    /NotificationInfo/*        (Dahua ITSAPI, JSON)                   │
│    /excelsoo/push + catch-all (Excelsoo Mode 5, form)                │
│    /hikvision/event[/<key>]   (Hikvision ISAPI, multipart XML)       │
└───────────────────────────┬──────────────────────────────────────────┘
                            │
┌───────────────────────────▼──────────────────────────────────────────┐
│ Business logic (app/services/)                                       │
│  camera_vendor.py   ← เลือกยี่ห้อ/ไม้กั้น/trust-list (ค่าเดียวทั้งระบบ)│
│  anpr_listener.py   ← dispatcher กลาง: snapshot→gate→DB→WS           │
│  dahua_its · excelsoo · hikvision           ← client ต่อยี่ห้อ         │
│  dahua_trust_list · excelsoo_trust_list · hikvision_trust_list        │
│  hikvision_led      ← ป้าย LED (เฉพาะ Hikvision)                     │
│  auth · membership · pricing · plate_match · ws_manager · archive …   │
└───────────────────────────┬──────────────────────────────────────────┘
                            │ SQLAlchemy
┌───────────────────────────▼──────────────────────────────────────────┐
│ SQLite  app/db/anpr.db                                               │
│  users · camera_configs · anpr_events · plate_list · members         │
│  parking_transactions · shift_submissions · member_payments · stamps │
│  equipment_logs · system_settings (camera_vendor / barrier_enabled / │
│                                    trust_list_enabled / ฯลฯ)         │
└───────────────────────────┬──────────────────────────────────────────┘
                            │ HTTP/CGI/ISAPI (LAN)
┌───────────────────────────▼──────────────────────────────────────────┐
│ กล้อง ANPR + ไม้กั้น (เลือกได้ชุดเดียวต่อระบบ)                        │
│  Dahua ITC  · Excelsoo X83E · Hikvision DS-TMC200-E1                 │
└──────────────────────────────────────────────────────────────────────┘
```

## 2. ทำไมต้องมีชั้น vendor

เดิมมี 3 repo ที่โค้ดเหมือนกัน ~93% ต่างกันแค่ "ชั้นกล้อง" การรวมจึงทำเป็น
**adapter layer** (`app/services/camera_vendor.py`) ที่ทุกส่วนของแอปเรียกผ่าน:

| ฟังก์ชัน | ใช้ทำอะไร |
|---|---|
| `current_vendor()` | ยี่ห้อที่ admin เลือก (แคช 5 วิ) |
| `barrier_enabled()` / `trust_list_enabled()` | สวิตช์เปิด-ปิดไม้กั้น / การนำทะเบียนขึ้น IPC |
| `make_client(cfg)` | คืน client ของยี่ห้อนั้น (API เดียวกันทุกยี่ห้อ) |
| `mark_seen()` / `get_last_frame()` | online tracking + ภาพ fallback จาก push |
| `sync_all()` / `eligible_plates()` | นำทะเบียนขึ้น IPC (วิธีตามยี่ห้อ) |
| `is_plate_in_trust_list()` | กล้องเปิดไม้กั้นเองไปแล้วหรือยัง (กันเปิดซ้ำ) |
| `dump_trust_list()` | ข้อมูลดีบั๊กของหน้า Settings |
| `push_info()` | สร้าง Push URL/ขั้นตอนตั้งค่ากล้องให้ UI |

ผลลัพธ์: `anpr_listener.py` และ router ทั้งหมด **ไม่รู้จักยี่ห้อ** — ไม่มี `if vendor == ...`
กระจายอยู่ทั่วโค้ด (เหลือเพียง guard ที่ push handler และสาขาเฉพาะ Excelsoo ที่แตะบัตร)

## 3. Flow หลัก

### 3.1 รับผลอ่านป้าย (push → event)

```
กล้อง ──push──▶ routers/<vendor>_push.py
                  │ 1. ตรวจว่ายี่ห้อที่เลือกตรงกับตัวเอง (ไม่งั้นตอบ ack เปล่า)
                  │ 2. แปลง payload → event dict กลาง
                  │    {license_plate, plate_color, confidence, direction, lane,
                  │     detected_vehicle_type, raw_xml, ...}
                  │ 3. dup filter (dup_filter_seconds) + camera cooldown (3 วิ)
                  ▼
             anpr_listener.dispatch_event(camera_key, cfg, event, jpeg, loop, plate_jpeg)
                  ├ _check_plate_status()  → allowed/blocked/unknown + vip/member/visitor
                  ├ should_open = allowed AND auto_open_allowed AND อยู่ในเวลาทำการ
                  ├ ขาออก: เปิดอัตโนมัติเฉพาะ VIP/Member ที่ไม่ค้างชำระ
                  │   (visitor/unknown/blocked/ค้างชำระ → รอแคชเชียร์เก็บเงินก่อน)
                  ├ ถ้าอยู่ใน trust list ของกล้อง → กล้องเปิดเอง (ไม่ยิงซ้ำ)
                  ├ ถ้า barrier_enabled → camera_vendor.make_client().control_barrier("on")
                  ├ LED scene (เฉพาะ Hikvision)
                  ├ บันทึก snapshot/plate image (บีบ ≤300KB) + AnprEvent
                  └ broadcast WebSocket → UI เด้ง event/modal คิดเงิน
                  ▼
             ตอบกล้องตามรูปแบบยี่ห้อ (JSON OpenStrobe / gpio_data / 200 OK)
```

### 3.2 นำทะเบียนขึ้น IPC (trust list sync)

```
main.py::_trust_list_sync_loop (ทุก 15 นาที; และเมื่อแก้สมาชิก/จ่ายเงิน/กดปุ่ม)
   eligible_plates() = VIP + Member ที่ไม่ค้างชำระ + ยังไม่หมดอายุ
        │
        ├ Dahua     : recordFinder → insert/remove TrafficRedList → verify
        ├ Hikvision : เทียบแคช → PUT/DELETE VCL
        └ Excelsoo  : diff → คิว whitelist_data → ส่งตอน heartbeat ถัดไป
```

### 3.3 ควบคุมไม้กั้นนอก push (manual / แตะบัตร / แคชเชียร์)

| ยี่ห้อ | วิธี |
|---|---|
| Dahua | CGI `trafficSnap.cgi?action=openStrobe` (ทันที) |
| Hikvision | ISAPI `PUT /ISAPI/ITC/Entrance/barrierGateCtrl` (ทันที) |
| Excelsoo | `queue_pending_open()` → แนบ `gpio_data` ใน response ของ push/heartbeat ถัดไป |

## 4. Authentication / Security

- Login → JWT (Bearer) เก็บใน localStorage; WebSocket ใช้ `?token=`
- `get_current_user` ทุก API, `require_admin` สำหรับ config/CRUD/ตั้งค่า
- รหัสผ่าน hash ด้วย bcrypt
- push endpoint ของกล้องไม่มี JWT (กล้องไม่รองรับ) → ควรจำกัดด้วย firewall/VLAN

## 5. ไฟล์สำคัญ

| ไฟล์ | หน้าที่ |
|---|---|
| `app/main.py` | สร้าง FastAPI, mount router ทั้งหมด, background loops (trust-list, LED watchdog) |
| `app/services/camera_vendor.py` | ★ adapter กลางของยี่ห้อกล้อง |
| `app/services/anpr_listener.py` | dispatcher กลาง (pipeline ของ event) |
| `app/routers/cameras.py` | snapshot / barrier / config CRUD / แตะบัตร / trust-list / LED test |
| `app/routers/settings.py` | ตั้งค่าทั้งระบบ รวม `/api/settings/device` |
| `app/templates/settings.html` + `app/static/settings.js` | หน้า Settings (dropdown ชุดอุปกรณ์, การ์ดกล้อง, LED) |
| `app/services/*_push` → `app/routers/*_push.py` | ตัวรับ push ของแต่ละยี่ห้อ |
| `app/services/*_trust_list.py` | การนำทะเบียนขึ้น IPC ของแต่ละยี่ห้อ |

## 6. ส่วนขยายในอนาคต

- เพิ่มยี่ห้อที่ 4 → ทำตามหัวข้อ 6 ใน [MULTI_VENDOR.md](MULTI_VENDOR.md)
- ต้องการแยกยี่ห้อต่อกล้อง (mixed site) → เพิ่มคอลัมน์ `vendor` ใน `camera_configs`
  แล้วเปลี่ยน `current_vendor()` เป็น `vendor_of(cfg)` (โครง adapter รองรับอยู่แล้ว)
- ต้องการเปิดใช้ฟีเจอร์ของ branch เดิม (กะอัตโนมัติ Excelsoo, void/force ของ Dahua)
  → พอร์ตเข้ามาได้โดยไม่กระทบชั้น vendor
