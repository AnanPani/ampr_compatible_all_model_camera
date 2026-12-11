# คู่มือระบบหลายยี่ห้อ (Multi-Vendor)

> เป้าหมาย: โค้ดชุดเดียวสำหรับ Dahua ITC / Excelsoo X83E / Hikvision DS-TMC200-E1
> โดยผู้ดูแลระบบเลือกยี่ห้อได้จากหน้า Settings — ไม่ต้องแก้โค้ด ไม่ต้องรีสตาร์ท server

---

## 1. ทำไมรวมได้ — อะไรเหมือน อะไรต่าง

ทั้ง 3 โปรเจ็คเดิมมาจาก repo เดียวกัน (branch `Dahua-ITSAPI` / `HIP` (Excelsoo) / `Hikvision`)
ส่วนที่เหมือนกันเกือบ 100%:

- เว็บแอปทั้งหมด (dashboard, cashier, members, plates, parking, reports, settings)
- ฐานข้อมูล/โมเดล, การคิดเงิน, ส่วนลด/ตราประปั้ม, กะพนักงาน, ใบเสร็จ, archive, backup
- `anpr_listener.dispatch_event()` — pipeline กลาง: บันทึกภาพ → ตัดสินใจเปิดไม้กั้น → เขียน DB → broadcast WS

ส่วนที่ต่างกันมีแค่ 3 อย่าง (คือสิ่งที่ผู้ใช้ขอให้รวม):

| # | ความต่าง | Dahua | Excelsoo | Hikvision |
|---|---|---|---|---|
| 1 | **รับผลตรวจจับ** | JSON push `/NotificationInfo/TollgateInfo` | form push `/excelsoo/push` (แยกด้วยฟิลด์ `type`) | multipart XML `/hikvision/event/<key>` |
| 2 | **เปิดไม้กั้น** | CGI `trafficSnap.cgi?action=openStrobe` (+ `OpenStrobe` ใน reply) | ฝัง `gpio_data` ใน response ของ push | ISAPI `barrierGateCtrl` (on/off/stop/locked) |
| 3 | **นำทะเบียนขึ้น IPC** | `TrafficRedList` (CGI recordUpdater/recordFinder) | `whitelist_data` ส่งตอน heartbeat | ISAPI `VCL` (PUT/DELETE) |

ความต่างเชิงสถาปัตยกรรมที่ส่งผลต่อพฤติกรรม:

- **Dahua / Hikvision pull ภาพสดได้** → ปุ่ม snapshot / แตะบัตร / manual entry ได้ภาพทันที
- **Excelsoo pull ไม่ได้ (push-only)** → ภาพสดมาจากเฟรมที่ push มาล่าสุด หรือ RTSP;
  การสั่งเปิดไม้กั้น/สั่งถ่าย ทำได้โดย "ฝากคำสั่งไปกับ response ของ push รอบถัดไป"
  (มีคิว `pending_open` + `soft_trigger`)
- **Dahua / Hikvision กล้องเปิดไม้กั้นเองได้** ถ้าทะเบียนอยู่ใน trust list → server ต้องรู้ว่ากล้อง
  เปิดไปแล้ว ไม่ยิงซ้ำ (กันไม้กั้นเปิด 2 ครั้ง) — ระบบเก็บแคชต่อกล้องไว้ตรวจ
- **Excelsoo กล้องไม่เคยเปิดเอง** (โหมด Control by server) → server ตอบ `gpio_data` ทุกครั้งที่อนุญาต
- **ป้าย LED มีเฉพาะ Hikvision** → UI ซ่อนส่วนตั้งค่า LED และไม่ยิงข้อความเมื่อเลือกยี่ห้ออื่น

---

## 2. สถาปัตยกรรมหลังรวม

```
                        ┌─────────────────────────────┐
   กล้อง Dahua ──JSON──▶│ routers/dahua_push.py       │──┐
   กล้อง Excelsoo ─form▶│ routers/excelsoo_push.py    │──┼─▶ anpr_listener.dispatch_event()
   กล้อง Hikvision ─XML▶│ routers/hikvision_push.py   │──┘        │
                        └─────────────────────────────┘            │
                                                                   ▼
                                              ┌────────────────────────────────────┐
                                              │ services/camera_vendor.py          │
                                              │  • current_vendor()                │
                                              │  • barrier_enabled()               │
                                              │  • trust_list_enabled()            │
                                              │  • make_client(cfg)                │
                                              │  • is_plate_in_trust_list()        │
                                              │  • sync_all(db) / eligible_plates  │
                                              │  • push_info(key, base)            │
                                              └────────────────────────────────────┘
                                                   │              │            │
                                        dahua_its.py    excelsoo.py   hikvision.py
                                     + dahua_trust_list  + excelsoo_trust_list
                                                        + hikvision_trust_list
```

### กติกาการเลือกยี่ห้อ (ค่าเดียวทั้งระบบ)

เก็บในตาราง `system_settings` (key-value):

| key | ค่า | ความหมาย |
|---|---|---|
| `camera_vendor` | `dahua` \| `excelsoo` \| `hikvision` | ยี่ห้อกล้องทั้งระบบ (ค่าเริ่มต้นจาก env `CAMERA_VENDOR`) |
| `barrier_enabled` | `1`/`0` | `0` = บันทึกเหตุการณ์/คิดเงินอย่างเดียว ไม่สั่งเปิดไม้กั้น |
| `trust_list_enabled` | `1`/`0` | `0` = ไม่ sync ทะเบียนขึ้นกล้อง และไม่ถือว่ากล้องเปิดไม้กั้นเอง |

- อ่านผ่าน `camera_vendor.py` (แคช 5 วินาที) — บันทึกจาก UI แล้วล้างแคชทันที
- **ไม้กั้น/IPC ล็อคตามยี่ห้อ** โดยอัตโนมัติ (ไม่ให้ตั้งขัดกัน เช่น กล้อง Dahua แต่ไม้กั้น Hikvision)
  แต่เปิด-ปิดแยกได้อิสระ
- router ของทั้ง 3 ยี่ห้อถูก mount พร้อมกันเสมอ; handler ของยี่ห้อที่ไม่ตรงจะตอบ 200 เปล่า ๆ
  (ไม่ประมวลผล) เพื่อกันกล้องตัวเก่ายิงเข้ามาปนหลังสลับยี่ห้อ

### จุดที่แก้จากโค้ดเดิม (เพื่อให้ยี่ห้ออื่นไม่ถูกเรียกผิด)

| ไฟล์ | เดิม | ใหม่ |
|---|---|---|
| `anpr_listener.py` | `from app.services.hikvision import HikvisionClient` | `camera_vendor.make_client(cfg)` + `is_plate_in_trust_list()` + guard LED |
| `cameras.py` | สร้าง `HikvisionClient` ตรง ๆ 6 จุด | `camera_vendor.make_client()` ทุกจุด; แตะบัตรแยกสาขา Excelsoo |
| `members.py`, `payments.py` | `hikvision_trust_list.trigger_sync_async` | `camera_vendor.trigger_trust_list_sync_async` |
| `cashier.py` | ยิง LED ทุกครั้งที่เก็บเงิน | ยิงเฉพาะเมื่อยี่ห้อ = Hikvision |
| `settings.py` | ไม่มีที่เลือกยี่ห้อ | + `GET/PUT /api/settings/device`; LED idle push เฉพาะ Hikvision |
| `main.py` | mount router เดียว + sync loop ของยี่ห้อเดียว | mount 3 router + loop เลือกยี่ห้อทุกรอบ + LED watchdog เฉพาะ Hikvision |

---

## 3. เลือกยี่ห้อ / ตั้งค่า (หน้า Settings)

เมนู: **⚙️ ตั้งค่า → 🧩 ชุดอุปกรณ์ (ยี่ห้อกล้อง)**

```
Model ตรวจจับ (ยี่ห้อกล้อง)  [ Dahua ITC ▾ ]
ไม้กั้น                      [ เปิดใช้งาน — สั่งเปิดไม้กั้นผ่านกล้อง (ตามยี่ห้อที่เลือก) ▾ ]
นำทะเบียนขึ้น IPC            [ เปิดใช้งาน — sync ทะเบียน VIP/Member ขึ้นเก็บในกล้อง ▾ ]
─────────────────────────────────────────────────────────
📡 ตรวจจับ: Dahua ITC — ITSAPI (JSON push)
🚧 ไม้กั้น (✅ เปิด): CGI trafficSnap.cgi?action=openStrobe (+ ฟิลด์ OpenStrobe ใน reply)
📥 นำทะเบียนขึ้น IPC (✅ เปิด): TrafficRedList ในตัวกล้อง (recordUpdater/recordFinder)
[ บันทึกชุดอุปกรณ์ ]
```

บันทึกแล้วผลที่เกิดขึ้นทันที:

1. การ์ดกล้องทุกตัวเปลี่ยน Push URL / badge / ขั้นตอนตั้งค่า ตามยี่ห้อใหม่
2. ปุ่ม "⚡ Sync ตอนนี้" ใช้วิธีของยี่ห้อใหม่ และเตะ sync รอบใหม่ให้อัตโนมัติ
3. ส่วนป้าย LED ถูกซ่อน/แสดงตามความสามารถของยี่ห้อ
4. ข้อความหัวเว็บ (brand) เปลี่ยนตามรุ่นที่เลือก

### สวิตช์ "ไม้กั้น" ปิดแล้วเกิดอะไร

- `dispatch_event` ไม่เรียก `control_barrier()` → ไม่มีคำสั่งไปกล้อง
- response ของ Excelsoo ไม่มี `gpio_data`
- `gate_opened` ใน event = `False`
- การบันทึก event / snapshot / popup คิดเงิน ยังทำงานครบ

### สวิตช์ "นำทะเบียนขึ้น IPC" ปิดแล้วเกิดอะไร

- background sync และปุ่ม sync จะไม่ทำอะไร (คืน `results` ว่าง)
- `is_plate_in_trust_list()` คืน `False` → server ตัดสินใจเปิดไม้กั้นเองทุกครั้ง
- ทะเบียนที่ค้างอยู่ในกล้องจากรอบก่อน **ยังไม่ถูกลบ** — ถ้าต้องการล้าง ให้เปิดสวิตช์
  แล้วแก้รายการทะเบียน (ระบบจะ reconcile และถอดตัวที่ไม่ควรอยู่ออก) หรือลบที่หน้าเว็บกล้อง

---

## 4. ตั้งค่ากล้องแต่ละยี่ห้อ

### 4.1 Dahua ITC (ITSAPI)

หน้าเว็บกล้อง → **Setup/Event → ITC** (หรือ **Network → Center/Platform**)

- Server Address = IP เครื่อง server, Port = พอร์ตของระบบ (เช่น 8000)
- ไม่ต้องตั้ง Path — กล้องต่อท้ายเอง (`/NotificationInfo/TollgateInfo` ฯลฯ)
- เปิด **Upload picture** (Normal/Cutout/Vehicle) ไม่งั้นภาพไม่ขึ้น
- ไม้กั้น: ระบบยิง CGI `openStrobe` และแนบ `OpenStrobe:true` ใน reply — ไม่ต้องตั้งโหมดไม้กั้นเพิ่ม
- ระบบ map กล้องด้วย **IP ต้นทาง** ของ push → IP ในการ์ดกล้องต้องตรงกับกล้องจริง
- trust list: ระบบเขียน `TrafficRedList` + `AuthorityList.OpenGate=true` ให้
  (ต้องตรวจว่ากล้องเปิด `TrafficStrobe.ControlType` ให้ใช้ trust list ด้วยถ้าต้องการให้เปิดเองทันที)

### 4.2 Excelsoo X83E (Open API Mode 5)

หน้าเว็บกล้อง → ตั้งค่าช่องทาง/เซิร์ฟเวอร์

- **Working mode = 5** (HTTP POST)
- Server Address / Port = เครื่อง server; **Path = `/excelsoo/push`**
  (ตั้งเป็น path อื่นก็ได้ — ระบบมี catch-all รับ POST ที่ไม่ตรง route ใด ๆ แล้วตรวจว่าเป็น Mode 5 จริง)
- **"Opens the entrance gate automatically" = Control by server** ← จำเป็น
  ไม่งั้น `gpio_data` ที่ server ตอบจะไม่มีผล
- แนะนำตั้ง RTSP ไว้ (ช่องภาพสด) เพราะกล้องรุ่นนี้ไม่มี CGI ให้ดึงภาพ
- แตะบัตรเลนมอเตอร์ไซค์: ระบบฝากคำสั่งเปิด + `triger_data` (สั่งถ่าย) ไปกับ push รอบถัดไป
  แล้วรอผลถ่ายกลับมาเป็น event

### 4.3 Hikvision DS-TMC200-E1 (ISAPI)

หน้าเว็บกล้อง → **Configuration → Network → Advanced Settings → Notify Surveillance Center**

- Destination IP/Port = เครื่อง server
- URL = `/hikvision/event/<camera_key>` (`camera_key` = `car_entry` / `car_exit` / `mc_entry` / `mc_exit`)
- ถ้ากล้องตั้ง URL เองไม่ได้ → ใช้ `/hikvision/event` แล้วให้ระบบจับคู่จาก IP ต้นทาง
- เปิด event **ANPR** (Configuration → Event → Smart Event) + **Upload Picture**
- ไม้กั้น: ระบบยิง `PUT /ISAPI/ITC/Entrance/barrierGateCtrl` (บน/ล่าง/หยุด/ล็อก)
  — endpoint นี้เป็นของกล้อง ANPR ตระกูลนี้โดยเฉพาะ
- trust list: ระบบ `PUT /ISAPI/ITC/Entrance/VCL` (`listType=0` = whitelist)
  ต้องตั้ง **Control Mode = By Camera** + **Whitelist Vehicle = Open Gate** ที่หน้าเว็บกล้อง
  ถ้าต้องการให้กล้องเปิดเองก่อน server ตอบ
- ป้าย LED: `POST /api/cameras/{key}/led/test` หรือหน้า Settings → 💡 ป้าย LED

---

## 5. Flow สำคัญ

### 5.1 ผลอ่านป้าย → เปิดไม้กั้น

```
กล้อง push ─▶ router ของยี่ห้อ (แปลงเป็น event dict กลาง)
           ─▶ camera_vendor.mark_seen(ip, frame)         # online + ภาพ fallback
           ─▶ dup filter / camera cooldown (ต่อกล้อง)
           ─▶ anpr_listener.dispatch_event(...)
                 ├─ _check_plate_status(plate)            # allow/block, VIP/member/visitor, ค้างชำระ
                 ├─ should_open? (allow + auto_open_allowed + เวลาทำการ)
                 ├─ ★ ขาออก: เปิดอัตโนมัติเฉพาะ VIP/Member ที่ไม่ค้างชำระ
                 │   (visitor/unknown/blocked/ค้างชำระ → ปิดไว้ รอแคชเชียร์เก็บเงิน)
                 ├─ ถ้าทะเบียนอยู่ใน trust list ของกล้อง ─▶ ถือว่ากล้องเปิดเอง (ไม่ยิงซ้ำ)
                 ├─ ถ้า barrier_enabled ─▶ client.control_barrier("on", gate)
                 ├─ ป้าย LED (Hikvision เท่านั้น)
                 └─ บันทึก snapshot + AnprEvent + broadcast WS
           ─▶ ตอบกล้อง (รูปแบบของแต่ละยี่ห้อ)
```

### 5.2 กฎการเปิดไม้กั้น (สำคัญ — กันรถออกฟรี)

| ทิศทาง | สถานะของรถ | ไม้กั้น |
|---|---|---|
| ขาเข้า | อยู่ใน allow list (vip/member/visitor) | เปิดอัตโนมัติ |
| ขาเข้า | unknown / blocked | ไม่เปิด (รปภ. กดเอง / เพิ่มทะเบียน) |
| **ขาออก** | **vip / member ที่ไม่ค้างชำระ** | **เปิดอัตโนมัติ (ผ่านฟรี)** |
| **ขาออก** | **visitor / unknown / blocked / member ค้างชำระ** | **ไม่เปิด — ต้องให้แคชเชียร์กด "เก็บเงิน" ก่อน** แล้ว client จึงเรียก `POST /api/cameras/barrier` เปิดให้ |
| ทั้งสองทาง | ปุ่ม manual / แตะบัตร / กรอกทะเบียนมือ (รปภ.) | เปิดทันที (เป็นการตัดสินใจของพนักงาน) |

> ⚠️ กฎนี้อยู่ใน `anpr_listener._dispatch()` — **เวอร์ชันก่อนแก้มีบั๊ก**: เช็คแค่
> "ทะเบียนอยู่ใน allow list" ทำให้รถ visitor ที่ถูกเพิ่มในลิสต์เพื่อเข้าลาน **ออกได้ฟรี**
> แม้ระบบจะคิดค่าจอดไว้แล้ว (พบกับกล้อง Dahua: ไม่มีทะเบียนในระบบ/ยังไม่จ่าย แต่ไม้กั้น
> เปิดให้ออกเอง และมีจำนวนเงินแสดงในหน้าจอ) — ตอนนี้ขาออกจะเปิดอัตโนมัติเฉพาะรถที่ไม่ต้อง
> จ่ายเท่านั้น
>
> ผลข้างเคียงที่ตั้งใจ: รถ visitor ที่ค่าจอดเป็น 0 บาท (อยู่ในช่วงฟรีนาทีที่ตั้งไว้) ก็ต้องให้
> แคชเชียร์กด "เก็บเงิน" (0 บาท) หนึ่งครั้งก่อนไม้กั้นเปิด — แลกกับความปลอดภัยว่าไม่มีรถ
> ออกโดยไม่ผ่านการตรวจของพนักงาน

### 5.3 นำทะเบียนขึ้น IPC

`main.py::_trust_list_sync_loop` ทุก 15 นาที (และเมื่อกดปุ่ม/แก้ข้อมูลสมาชิก/บันทึกชำระ):

```
eligible_plates(db) = VIP ทุกคน + Member ที่ไม่ค้างชำระ + ยังไม่หมดอายุ (ไม่รวม visitor)
        │
        ├─ Dahua     : recordFinder (ดึงของจริง) → insert/remove → verify อีกครั้ง
        ├─ Hikvision : เทียบแคชที่ push สำเร็จ → PUT/DELETE VCL
        └─ Excelsoo  : diff กับแคช → เข้าคิว whitelist_data → ส่งตอน heartbeat ถัดไป
```

---

## 6. เพิ่มยี่ห้อที่ 4 (ถ้าต้องการ)

1. สร้าง `app/services/<brand>.py` — client ที่มี public API:
   `get_snapshot(channel)`, `control_barrier(operation, barrier_gate_num)`, `ping()`, `diagnose()`
   + `mark_seen(ip, frame)` / `get_last_frame(ip)`
2. สร้าง `app/services/<brand>_trust_list.py` — `eligible_plates`, `sync_all_cameras`,
   `trigger_sync_async`, `is_plate_in_camera_trust_list` (ถ้ากล้องเปิดเองได้)
3. สร้าง `app/routers/<brand>_push.py` — แปลง payload → event dict แล้วเรียก `dispatch_event`
   พร้อม guard: `if camera_vendor.current_vendor() != "...": return ack`
4. เพิ่มใน `camera_vendor.py`: ค่า `VENDOR_*`, `VENDOR_INFO[...]`, และสาขาใน
   `make_client` / `mark_seen` / `get_last_frame` / `_trust_module` / `dump_trust_list`
5. `main.py` — `include_router`
6. UI ไม่ต้องแก้ — สร้างจากการ์ดจาก `VENDOR_INFO` (`push_url_suffix`, `setup_steps`, `has_led`, ...)

---

## 7. ทดสอบ / ตรวจสอบ

```powershell
# รัน server
py -3 -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# ทดสอบ API ครบ 3 ยี่ห้อ (สลับยี่ห้อ, trust-list, push, LED guard, barrier off)
py -3 _tools\smoke_vendor.py http://127.0.0.1:8000

# ทดสอบ push จริง Dahua (JSON) + Hikvision (XML/multipart)
py -3 _tools\smoke_push_e2e.py http://127.0.0.1:8000

# เปิด Chrome ตรวจหน้า Settings (dropdown/LED/push URL) + ถ่าย screenshot
py -3 _tools\ui_check.py http://127.0.0.1:8000 _diffs\ui-settings.png
```

จุดที่ควรตรวจด้วยมือหลังติดตั้งหน้างาน:

- `/healthz` คืน `{"status":"ok","vendor":"..."}` ตรงกับยี่ห้อที่เลือก
- กด **🔌 ทดสอบเชื่อมต่อ** ทุกกล้อง → ต้องขึ้น ✅ พร้อมเหตุผลที่ตรงกับโปรโตคอลของยี่ห้อ
- วิ่งรถทะเบียนที่อยู่ใน allow list → ไม้กั้นเปิด + event ขึ้นหน้า dashboard + ภาพมา
- ทะเบียนที่ไม่อยู่ใน list → ไม่เปิด (แต่บันทึก event)
- กด **⚡ Sync ตอนนี้** → เห็นผลต่อกล้อง (Dahua/Hikvision: +n/-n ; Excelsoo: คิว n รายการ)
- เปิด/ปิดสวิตช์ **ไม้กั้น** แล้ววิ่งรถซ้ำ → ต้องไม่มีการสั่งเปิด

---

## 8. ข้อจำกัดที่ควรรู้

| เรื่อง | Dahua | Excelsoo | Hikvision |
|---|---|---|---|
| ภาพสดแบบ pull | ✅ `snapshot.cgi` | ❌ (ใช้ RTSP หรือเฟรมจาก push) | ✅ ISAPI picture |
| เปิดไม้กั้นนอก push (manual/แตะบัตร) | ✅ ทันที (CGI) | ⏳ รอ push/heartbeat รอบถัดไป | ✅ ทันที (ISAPI) |
| ตรวจว่ากล้องเก็บทะเบียนจริงไหม | ✅ query กลับได้ | ❌ (best-effort cache) | ❌ (เทียบแคช) |
| กล้องเปิดไม้กั้นเองได้ | ✅ (TrafficRedList) | ❌ (Control by server) | ✅ (VCL + By Camera) |
| ป้าย LED | ❌ | ❌ | ✅ |

### หมายเหตุการย้ายจากโปรเจ็คเดิม

- ฐานข้อมูลเดิมของแต่ละไซต์ใช้ได้เลย (schema เดียวกัน) — เพียงตั้ง `camera_vendor` ในหน้า Settings
  ให้ตรงกับกล้องที่มีอยู่ (หรือ seed จาก env `CAMERA_VENDOR` ก่อน start ครั้งแรก)
- ค่า `camera_configs.model` เป็นเพียงข้อความแสดงผล — ระบบใช้ `camera_vendor` เป็นตัวตัดสินจริง
- ฟีเจอร์ที่ **ไม่ถูกพอร์ตเข้ามา** ตามที่ตกลง: ตั้งเวลาเริ่มกะอัตโนมัติของ Excelsoo branch
  และปุ่มยกเลิกรถออก (void)/force-confirm/ระงับสมาชิกแบบกดเดียวของ Dahua branch
  (ถ้าต้องการภายหลัง สามารถพอร์ตกลับได้โดยไม่กระทบชั้น vendor)
- ค่าที่ตั้งในหน้า Settings ถูกแคช 5 วินาทีต่อโปรเซส — ถ้ารัน uvicorn หลาย worker
  (`--workers N`) การเปลี่ยนยี่ห้อจะมีผลครบทุก worker ภายใน ~5 วินาที
  (แนะนำรัน worker เดียวสำหรับระบบนี้ เพราะมี background loop/คิวในหน่วยความจำอยู่แล้ว)
