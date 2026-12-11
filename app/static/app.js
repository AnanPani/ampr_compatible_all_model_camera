// =================================================================
// ANPR Snap Monitor — front-end
// =================================================================

let ACTIVE_CAMS = [];

// ---------- Auth ----------
function getToken() { return localStorage.getItem("token"); }
// หน้า login ที่เหมาะกับ role ที่เคย login (admin → /admin, อื่นๆ → /login)
function loginUrl() {
  try { return JSON.parse(localStorage.getItem("user") || "{}").role === "admin" ? "/admin" : "/login"; }
  catch { return "/login"; }
}
function api(path, options = {}) {
  const opts = { ...options, headers: { ...(options.headers || {}) } };
  const token = getToken();
  if (token) opts.headers["Authorization"] = "Bearer " + token;
  // FormData ต้องให้ browser ใส่ multipart boundary เอง — ห้ามตั้ง Content-Type
  if (options.body && !(options.body instanceof FormData) && !opts.headers["Content-Type"]) {
    opts.headers["Content-Type"] = "application/json";
  }
  return fetch(path, opts).then((res) => {
    if (res.status === 401) {
      const url = loginUrl();
      localStorage.clear();
      location.href = url;
      throw new Error("unauthorized");
    }
    return res;
  });
}
function logout() { const url = loginUrl(); localStorage.clear(); location.href = url; }

// ---------- Toast ----------
function toast(msg, type = "info") {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = "toast " + type + " show";
  setTimeout(() => { t.className = "toast"; }, 3000);
}

// ---------- View routing ----------
// 3 เมนูตราประทับ (รายวัน/เดือน/ปี) ใช้ view เดียวกัน (#view-stamp-report) ต่าง granularity
const _STAMP_GRAN_MENU = { "stamp-day": "day", "stamp-month": "month", "stamp-year": "year" };

function showView(name) {
  document.querySelectorAll(".view").forEach(v => v.classList.remove("active"));
  document.querySelectorAll(".side-item").forEach(s => s.classList.remove("active"));
  if (_STAMP_GRAN_MENU[name]) {
    document.getElementById("view-stamp-report").classList.add("active");
    document.querySelectorAll(`.side-item[data-view="${name}"]`).forEach(s => s.classList.add("active"));
    setSrGran(_STAMP_GRAN_MENU[name]);
    return;
  }
  const view = document.getElementById("view-" + name);
  if (view) view.classList.add("active");
  document.querySelectorAll(`.side-item[data-view="${name}"]`).forEach(s => s.classList.add("active"));
  if (name === "history") loadHistory();
  if (name === "my-shift") loadMyShiftPage();
  if (name === "plates") loadPlates();
  if (name === "members") loadMembers();
  if (name === "parking") loadParkingInside();
  if (name === "cashier") initCashierView();
  if (name === "receipts") setTimeout(() => document.getElementById("rc-lookup-plate")?.focus(), 50);
  if (name === "pricing") loadPricingEditor();
  if (name === "discount") loadDiscountEditor();
  if (name === "receipt") loadReceiptForm();
  if (name === "reports") { loadReports(); loadLatestSnaps(); }
  if (name === "monthly") loadMonthlyReport();
  if (name === "stamp-report") loadStampReport();
  if (name === "transactions") loadTransactions();
  if (name === "shift-summary") loadShiftSummary();
  if (name === "users") loadUsers();
  if (name === "reset") loadResetView();
  if (name === "stamps") loadStamps();
  if (name === "overdue") loadOverdue();
  if (name === "site") loadSiteConfig();
  if (name === "equipment") loadEquipment();
}

// ---------- Bootstrap ----------
let CURRENT_USER = null;

async function bootstrap() {
  if (!getToken()) { location.href = loginUrl(); return; }

  // ---- step 1: auth/me (จำเป็น — ถ้าพังต้องกลับไป login) ----
  let me;
  try {
    const res = await api("/api/auth/me");
    if (!res.ok) throw new Error("auth/me HTTP " + res.status);
    me = await res.json();
    CURRENT_USER = me;
  } catch (e) {
    console.error("[bootstrap] auth/me failed:", e);
    // เปิด layout ขึ้นมาก่อนเพื่อให้เห็น error
    document.body.classList.add("ready");
    toast("โหลดข้อมูลผู้ใช้ไม่สำเร็จ: " + e.message, "error");
    return;
  }

  try {
    document.getElementById("user-name").textContent = me.full_name || me.username;
    const shiftLabel = (me.active_shift === "night") ? "กะดึก 🌙" : "กะเช้า 🌞";
    document.getElementById("user-role").textContent =
      me.role === "admin" ? "ผู้ดูแลระบบ" : `พนักงาน · ${shiftLabel}`;

    document.querySelectorAll("[data-role]").forEach(el => {
      el.style.display = (el.dataset.role === me.role) ? "" : "none";
    });

    showView(me.role === "admin" ? "reports" : "dashboard");
  } catch (e) {
    console.error("[bootstrap] view setup failed:", e);
  }

  // ---- กางหน้าจอเสมอ — error อะไรหลังจากนี้ห้ามกลบ UI ----
  document.body.classList.add("ready");

  // ---- step 2: โหลดกล้อง (ไม่บังคับ — ถ้าพังก็แค่ไม่มี grid) ----
  let cams = [];
  try {
    cams = await api("/api/cameras").then(r => r.json());
  } catch (e) {
    console.error("[bootstrap] cameras failed:", e);
    toast("โหลดรายการกล้องไม่สำเร็จ", "error");
  }
  ACTIVE_CAMS = cams;

  // ---- แสดงรุ่นอุปกรณ์ที่เลือกอยู่ (Settings → ชุดอุปกรณ์) ที่หัวเว็บ ----
  // ทำแบบไม่บังคับ — ถ้าดึงไม่ได้ก็ปล่อยข้อความกลาง ๆ ไว้ ไม่กระทบการใช้งาน
  // (วางไว้ก่อน render ส่วนอื่น เพื่อให้หัวเว็บถูกต้องแม้ส่วนอื่นมีปัญหา)
  try {
    const dev = await api("/api/settings/device").then(r => r.json());
    const brandEl = document.getElementById("brand-sub");
    if (brandEl && dev.label) brandEl.textContent = `${dev.label} · LPR`;
  } catch (e) { /* ไม่สำคัญ */ }

  renderCameraGrid(cams);
  renderCameraFilter(cams);
  updateOnlinePill(cams);

  document.querySelectorAll(".side-item[data-view]").forEach(el => {
    el.addEventListener("click", () => showView(el.dataset.view));
  });

  if (CURRENT_USER && CURRENT_USER.role === "admin") {
    loadStats();
    setInterval(() => { refreshCameraStatus(); loadStats(); }, 20000);
  } else {
    setInterval(() => { refreshCameraStatus(); }, 20000);
  }

  loadInitialLatest();
  loadInitialFeed();
  startSnapshotLoop();
  connectWS();
  watchModalsForQueue();
}

// ---------- Camera grid (Snap Monitor cards) ----------
const SVG_CAMERA = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>`;
const SVG_CAR  = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M5 17H3a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2h13l3 4v3a2 2 0 0 1-2 2h-1"/><circle cx="7.5" cy="17.5" r="2.5"/><circle cx="17.5" cy="17.5" r="2.5"/></svg>`;
const SVG_MC   = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><circle cx="5.5" cy="17.5" r="3.5"/><circle cx="18.5" cy="17.5" r="3.5"/><path d="M15 6h-5L7 17"/><path d="M15 6l3 5h-5l-2 6"/></svg>`;

function camTypeIcon(key) {
  if (key.startsWith("mc")) return SVG_MC;
  return SVG_CAR;
}
function camNumber(key) {
  const order = ["car_entry", "car_exit", "mc_entry", "mc_exit"];
  const i = order.indexOf(key);
  return i >= 0 ? i + 1 : "?";
}
function camDisplayName(key, fallback) {
  const map = {
    car_entry: "รถยนต์ทางเข้า",
    car_exit:  "รถยนต์ทางออก",
    mc_entry:  "มอเตอร์ไซค์ทางเข้า",
    mc_exit:   "มอเตอร์ไซค์ทางออก",
  };
  return map[key] || fallback || key;
}

function renderCameraGrid(cams) {
  const grid = document.getElementById("cam-grid-area");
  // หน้านี้ไม่มีกล่องกริดกล้อง (เช่น admin เริ่มที่หน้าภาพรวม/รายงาน) — ข้ามไป ไม่ให้ throw
  // (เดิม throw แล้วทำให้ bootstrap ที่เหลือ — ป้ายชื่อรุ่น, ปุ่มเมนู, WebSocket — ไม่ถูกตั้งค่า)
  if (!grid) return;
  if (!cams || cams.length === 0) {
    grid.innerHTML = `<div class="placeholder-view">
      <div class="ph-icon">${SVG_CAMERA}</div>
      <h2>ยังไม่มีกล้องที่เปิดใช้งาน</h2>
      <p>ไปที่หน้า <a href="/settings" style="color:var(--gold)">ตั้งค่ากล้อง</a> เพื่อเปิดกล้อง</p>
    </div>`;
    return;
  }
  grid.innerHTML = cams.map(c => {
    const onlineBadge = c.online
      ? `<span class="cam-online-badge"><span class="dot"></span>ออนไลน์</span>`
      : `<span class="cam-online-badge off"><span class="dot"></span>ออฟไลน์</span>`;
    return `
      <div class="cam-panel cam-${c.key}">
        <div class="cam-head">
          <div class="cam-head-left">
            ${camTypeIcon(c.key)}
            <b>กล้อง ${camNumber(c.key)}</b> · ${camDisplayName(c.key, c.name)}
          </div>
          ${onlineBadge}
        </div>
        <div class="cam-body" id="cam-body-${c.key}">
          ${c.online
            ? `<img id="snap-${c.key}" alt="${c.name}" />
               <button class="refresh-btn" onclick="refreshSnap('${c.key}')">⟳</button>
               <div class="cam-overlay-plate" id="overlay-plate-${c.key}">--</div>
               <div class="cam-overlay-status" id="overlay-status-${c.key}">
                 <span class="badge badge-mystery">❓ ไม่รู้จัก</span>
               </div>
               <div class="cam-overlay-vehicle" id="overlay-vehicle-${c.key}"></div>`
            : `<div class="cam-offline-mask">
                 ${SVG_CAMERA}
                 <div class="warn">เชื่อมต่อกล้องไม่ได้</div>
                 <div>ยังไม่มีภาพ</div>
               </div>`}
        </div>
        <div class="cam-actions">
          <div class="cam-action-btns">
            <button class="cam-btn up"   onclick="controlGate('${c.key}','on')">↑ เปิด</button>
            <button class="cam-btn down" onclick="controlGate('${c.key}','off')">↓ ปิด</button>
            <button class="cam-btn stop" onclick="controlGate('${c.key}','stop')">■ หยุด</button>
          </div>
          <div>
            <span class="cam-foot-ip">${c.ip}</span>
            <span class="cam-foot-time" id="time-${c.key}">--:--:--</span>
          </div>
        </div>
      </div>`;
  }).join("");
}

function updateOnlinePill(cams) {
  const on = cams.filter(c => c.online).length;
  const pill = document.getElementById("online-pill");
  if (pill) pill.textContent = `${on}/${cams.length} ออนไลน์`;
}

function renderCameraFilter(cams) {
  const sel = document.getElementById("f-camera");
  if (!sel) return;
  sel.innerHTML = '<option value="">ทุกกล้อง</option>' +
    cams.map(c => `<option value="${c.key}">${camDisplayName(c.key, c.name)}</option>`).join("");
}

async function refreshCameraStatus() {
  try {
    const cams = await api("/api/cameras").then(r => r.json());
    // ถ้าจำนวน/สถานะ online เปลี่ยน → re-render grid
    const same = cams.length === ACTIVE_CAMS.length
      && cams.every((c, i) => ACTIVE_CAMS[i] && c.key === ACTIVE_CAMS[i].key && c.online === ACTIVE_CAMS[i].online);
    ACTIVE_CAMS = cams;
    updateOnlinePill(cams);
    if (!same) {
      renderCameraGrid(cams);
      startSnapshotLoop();
    }
  } catch (e) { /* ignore */ }
}

// ---------- Snapshot polling ----------
let _snapInterval = null;
function refreshSnap(key) {
  const img = document.getElementById("snap-" + key);
  if (!img) return;
  api("/api/cameras/" + key + "/snapshot?t=" + Date.now())
    .then(r => r.ok ? r.blob() : Promise.reject())
    .then(blob => {
      const url = URL.createObjectURL(blob);
      const old = img.dataset.objurl;
      img.src = url;
      img.dataset.objurl = url;
      if (old) URL.revokeObjectURL(old);   // กัน memory รั่ว (รีเฟรชถี่)
    })
    .catch(() => {/* keep last image */});
}
function startSnapshotLoop() {
  if (_snapInterval) clearInterval(_snapInterval);
  ACTIVE_CAMS.forEach(c => c.online && refreshSnap(c.key));
  // รีเฟรชถี่ขึ้นเพื่อภาพสด RTSP (เฟรมอยู่ใน memory ฝั่ง server แล้ว ดึงเร็ว)
  _snapInterval = setInterval(() => {
    ACTIVE_CAMS.forEach(c => c.online && refreshSnap(c.key));
  }, 1500);
}

// ---------- Barrier ----------
async function controlGate(camera_key, operation) {
  const labels = { on: "ยกขึ้น", off: "ปิดลง", stop: "หยุด", locked: "ล็อก" };
  if (!confirm(`สั่ง "${labels[operation]}" ที่กล้อง ${camera_key}?`)) return;
  try {
    const res = await api("/api/cameras/barrier", {
      method: "POST",
      body: JSON.stringify({ camera_key, operation, barrier_gate_num: 1 }),
    });
    if (!res.ok) throw new Error(await res.text());
    toast(`ส่ง "${labels[operation]}" สำเร็จ`, "success");
  } catch (e) {
    toast("ผิดพลาด: " + e.message, "error");
  }
}

// แปลงสีป้ายทะเบียนที่ API ส่งมา → สไตล์พื้น/ตัวอักษรให้เหมือนป้ายจริง
// คืน null ถ้าไม่รู้จักสี (ให้ใช้สไตล์ทองเริ่มต้นจาก CSS)
function plateColorStyle(plateColor) {
  const c = (plateColor || "").toLowerCase().trim();
  const MAP = {
    white:  { bg: "#f3f4f6", fg: "#0c1320", bd: "#c7ccd6" },
    yellow: { bg: "#f5c518", fg: "#0c1320", bd: "#c79a00" },
    blue:   { bg: "#1e5fd6", fg: "#ffffff", bd: "#1748a8" },
    green:  { bg: "#1f9d55", fg: "#ffffff", bd: "#177a42" },
    red:    { bg: "#d63333", fg: "#ffffff", bd: "#a82424" },
    black:  { bg: "#15171c", fg: "#ffffff", bd: "#4a4f5a" },
    orange: { bg: "#e07b1a", fg: "#0c1320", bd: "#b5610e" },
  };
  // เผื่อกล้องส่งชื่อสีภาษาไทย
  const TH = {
    "ขาว": "white", "เหลือง": "yellow", "ฟ้า": "blue", "น้ำเงิน": "blue",
    "เขียว": "green", "แดง": "red", "ดำ": "black", "ส้ม": "orange",
  };
  return MAP[c] || MAP[TH[c]] || null;
}

// ---------- Latest plate overlay per camera ----------
function setOverlay(camera_key, ev) {
  const plate = document.getElementById("overlay-plate-" + camera_key);
  const status = document.getElementById("overlay-status-" + camera_key);
  const vehicle = document.getElementById("overlay-vehicle-" + camera_key);
  const time = document.getElementById("time-" + camera_key);

  // อัปเดตภาพ overlay ทันทีจาก snapshot ของ event นี้โดยตรง (ไม่ต้องรอ poll /snapshot รอบถัดไป)
  // กล้อง Dahua ITC pull ภาพสดได้จริง แต่ตอนมี event ใหม่เข้ามาใช้ภาพที่แนบมากับ event เลยเร็วกว่า
  const img = document.getElementById("snap-" + camera_key);
  if (img && ev) {
    const src = ev.snapshot_path || ev.plate_image_path;
    if (src) img.src = src;
  }
  if (plate && ev) {
    const raw = (ev.license_plate || "").trim();
    const unread = !raw || raw.toLowerCase() === "unknown";
    if (unread) {
      // อ่านป้ายไม่ออก → โทนม่วงลึกลับ น่าสงสัย แทนคำว่า "unknown" ดิบ ๆ
      plate.textContent = "❓ ไม่ทราบ";
      plate.style.background = "rgba(168,85,247,.18)";
      plate.style.color = "#d8b4fe";
      plate.style.borderColor = "rgba(168,85,247,.5)";
      plate.style.textShadow = "0 0 14px rgba(168,85,247,.6)";
      plate.style.letterSpacing = "1px";
    } else {
      plate.textContent = raw;
      plate.style.letterSpacing = "";
      const st = plateColorStyle(ev.plate_color);
      if (st) {
        plate.style.background = st.bg;
        plate.style.color = st.fg;
        plate.style.borderColor = st.bd;
        plate.style.textShadow = "none";
      } else {
        // ไม่รู้สี → คืนค่าให้ใช้สไตล์ทองเดิมจาก CSS
        plate.style.background = "";
        plate.style.color = "";
        plate.style.borderColor = "";
        plate.style.textShadow = "";
      }
    }
  }
  if (status && ev) status.innerHTML = badgeForStatus(ev.list_status);
  if (vehicle && ev) vehicle.textContent = ev.vehicle_type === "motorcycle" ? "🏍️" : "🚗";
  if (time && ev) {
    const d = new Date(ev.event_time);
    time.textContent = d.toLocaleTimeString("th-TH", { hour12: false });
  }
}

async function loadInitialLatest() {
  try {
    const data = await api("/api/events/latest").then(r => r.json());
    ACTIVE_CAMS.forEach(c => { if (data[c.key]) setOverlay(c.key, data[c.key]); });
  } catch (e) { /* ignore */ }
}

// ---------- Event feed (right sidebar) ----------
async function loadInitialFeed() {
  try {
    const events = await api("/api/events?limit=15").then(r => r.json());
    const feed = document.getElementById("event-feed-list");
    feed.innerHTML = "";
    events.forEach(ev => addFeedItem(ev, false));
  } catch (e) { /* ignore */ }
}

function addFeedItem(ev, prepend = true) {
  const feed = document.getElementById("event-feed-list");
  if (!feed) return;
  const t = new Date(ev.event_time).toLocaleTimeString("th-TH", { hour12: false });
  const dir = ev.direction || (ev.camera_key && ev.camera_key.endsWith("entry") ? "in" : "out");
  const isIn = dir === "in" || dir === "forward";
  const cls = ev.list_status === "blocked" ? "block" : (isIn ? "in" : "out");
  const arrow = isIn ? "→ เข้า" : "→ ออก";
  const thumb = ev.snapshot_path
    ? `<img class="thumb" src="${ev.snapshot_path}" onclick="showImg('${ev.snapshot_path}')" />`
    : `<div class="thumb-empty">${SVG_CAMERA}</div>`;

  const div = document.createElement("div");
  div.className = "feed-item " + cls;
  div.innerHTML = `
    ${thumb}
    <div>
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <span class="plate">${ev.license_plate || "—"}</span>
        ${badgeForStatus(ev.list_status)}
      </div>
      <div class="row2">
        <span class="time">${t}</span>
        <span class="arrow">${arrow}</span>
      </div>
    </div>`;
  if (prepend) feed.prepend(div); else feed.append(div);
  while (feed.children.length > 30) feed.removeChild(feed.lastChild);
}

function badgeForStatus(s) {
  if (s === "allowed") return '<span class="badge badge-allow">อนุญาต</span>';
  if (s === "blocked") return '<span class="badge badge-block">ห้าม</span>';
  return '<span class="badge badge-mystery">❓ ไม่รู้จัก</span>';
}

// ---------- Stats (top 4 cards + bottom widgets) ----------
async function loadStats() {
  try {
    const [s, parking] = await Promise.all([
      api("/api/dashboard/stats").then(r => r.json()),
      api("/api/parking/status").then(r => r.json()),
    ]);
    document.getElementById("st-in").textContent     = s.entries_today;
    document.getElementById("st-out").textContent    = s.exits_today;
    document.getElementById("st-member").textContent = s.members_count;
    document.getElementById("st-black").textContent  = s.blacklist_count;
    document.getElementById("sum-in").textContent    = s.entries_today;
    document.getElementById("sum-out").textContent   = s.exits_today;
    document.getElementById("sum-inside").textContent = parking.total.occupied;
    const cap = parking.total.capacity || 1;
    const pct = Math.round((parking.total.occupied / cap) * 100);
    document.getElementById("sum-pct").textContent = pct;

    renderHourlyChart(s.hourly);
    renderTypeDonut(s.by_type);
  } catch (e) { console.error("stats:", e); }
}

function renderHourlyChart(hourly) {
  const svg = document.getElementById("hourly-chart");
  if (!svg) return;
  const W = 720, H = 200, PAD = { l: 30, r: 10, t: 10, b: 24 };
  const innerW = W - PAD.l - PAD.r;
  const innerH = H - PAD.t - PAD.b;
  const max = Math.max(1, ...hourly.flatMap(h => [h.in, h.out]));
  const step = innerW / 23;

  const lineFor = (key, color) => {
    const pts = hourly.map((h, i) => {
      const x = PAD.l + i * step;
      const y = PAD.t + innerH - (h[key] / max) * innerH;
      return `${x},${y}`;
    });
    return `<polyline points="${pts.join(" ")}" fill="none" stroke="${color}" stroke-width="2" />` +
      pts.map(p => {
        const [x, y] = p.split(",");
        return `<circle cx="${x}" cy="${y}" r="2.5" fill="${color}" />`;
      }).join("");
  };

  let grid = "";
  for (let i = 0; i <= 4; i++) {
    const y = PAD.t + (innerH * i / 4);
    grid += `<line x1="${PAD.l}" x2="${W-PAD.r}" y1="${y}" y2="${y}" stroke="#243352" stroke-width="1" />`;
  }
  let xlabels = "";
  for (let h = 0; h < 24; h += 3) {
    const x = PAD.l + h * step;
    xlabels += `<text x="${x}" y="${H-6}" fill="#5e6f8b" font-size="10" text-anchor="middle">${h}</text>`;
  }
  let ylabels = "";
  for (let i = 0; i <= 4; i++) {
    const y = PAD.t + (innerH * i / 4) + 3;
    const v = Math.round(max - (max * i / 4));
    ylabels += `<text x="${PAD.l-6}" y="${y}" fill="#5e6f8b" font-size="10" text-anchor="end">${v}</text>`;
  }

  svg.innerHTML = grid + xlabels + ylabels +
    lineFor("in", "#3b82f6") +
    lineFor("out", "#10b981");
}

function renderTypeDonut(by_type) {
  const svg = document.getElementById("type-donut");
  const legend = document.getElementById("type-legend");
  if (!svg) return;
  const car = by_type.car || 0;
  const mc  = by_type.motorcycle || 0;
  const total = car + mc;
  const r = 45, c = 60;
  const circ = 2 * Math.PI * r;

  if (total === 0) {
    svg.innerHTML = `
      <circle cx="${c}" cy="${c}" r="${r}" stroke="#243352" stroke-width="14" fill="none" />
      <text x="${c}" y="${c+4}" fill="#8a9bb8" font-size="12" text-anchor="middle">ไม่มีข้อมูล</text>`;
    legend.innerHTML = `
      <div class="row"><span class="label"><i class="dot" style="background:#3b82f6"></i>รถยนต์</span><b>0</b><span class="pct">0%</span></div>
      <div class="row"><span class="label"><i class="dot" style="background:#f59e0b"></i>มอเตอร์ไซค์</span><b>0</b><span class="pct">0%</span></div>`;
    return;
  }
  const carLen = (car / total) * circ;
  const mcLen  = (mc  / total) * circ;
  svg.innerHTML = `
    <circle cx="${c}" cy="${c}" r="${r}" stroke="#243352" stroke-width="14" fill="none" />
    <circle cx="${c}" cy="${c}" r="${r}" stroke="#3b82f6" stroke-width="14" fill="none"
      stroke-dasharray="${carLen} ${circ}" transform="rotate(-90 ${c} ${c})" />
    <circle cx="${c}" cy="${c}" r="${r}" stroke="#f59e0b" stroke-width="14" fill="none"
      stroke-dasharray="${mcLen} ${circ}" stroke-dashoffset="${-carLen}" transform="rotate(-90 ${c} ${c})" />
    <text x="${c}" y="${c-4}" fill="#e6edf7" font-size="16" text-anchor="middle" font-weight="700">${total}</text>
    <text x="${c}" y="${c+12}" fill="#8a9bb8" font-size="9" text-anchor="middle">คัน</text>`;

  const pct = (n) => total ? Math.round((n / total) * 100) : 0;
  legend.innerHTML = `
    <div class="row"><span class="label"><i class="dot" style="background:#3b82f6"></i>รถยนต์</span><b>${pct(car)}%</b><span class="pct">${car} คัน</span></div>
    <div class="row"><span class="label"><i class="dot" style="background:#f59e0b"></i>มอเตอร์ไซค์</span><b>${pct(mc)}%</b><span class="pct">${mc} คัน</span></div>`;
}

// ============================================================
// MODAL QUEUE — เด้ง modal ทีละใบ (รถเข้ารัวๆ จะเข้าคิว ไม่ซ้อนกันจน รปภ. ทำไม่ทัน)
// ============================================================
let _modalQueue = [];
let _modalActive = false;
let _activeModalKey = null;
const MODAL_QUEUE_DELAY = 350;   // ms หน่วงสั้นๆ ก่อนเด้งคิวถัดไป (สมูท ต่อเนื่อง)

function _modalKind(ev) {
  // VIP หรือ Member (จ่ายรายเดือนแล้ว — backend downgrade เป็น visitor ให้เองถ้าค้างชำระ)
  // ที่อยู่ allow-list → เข้า-ออกได้เลย ไม่เด้ง popup ทั้งขาเข้าและขาออก (ไม่ต้องคิดเงินหน้าตู้)
  if ((ev.member_level === "vip" || ev.member_level === "member") && ev.list_status === "allowed") {
    return null;
  }
  const dir = ev.direction || (ev.camera_key && ev.camera_key.includes("exit") ? "out" : "in");
  const isOut = dir === "out" || dir === "backward";
  if (isOut) return "exit";                        // ขาออก → เด้ง Exit Modal คิดเงินเสมอ
  if (ev.list_status === "unknown") return "unknown"; // ขาเข้า + ป้ายไม่รู้จัก
  return null;                                      // ขาเข้าปกติ (allow/block) → ไม่ต้องเด้ง
}

function _modalKey(ev) { return `${ev.license_plate || "?"}|${_modalKind(ev)}`; }

// รับ event เข้าคิว (แทนการเด้ง modal ทันที)
function enqueueModal(ev) {
  if (!_modalKind(ev)) return;
  const key = _modalKey(ev);
  // กันซ้ำ: ทะเบียน+ทิศเดียวกับที่กำลังเปิดอยู่ หรือค้างในคิวแล้ว → ไม่เข้าคิวซ้ำ
  if (key === _activeModalKey) return;
  if (_modalQueue.some(e => _modalKey(e) === key)) return;
  _modalQueue.push(ev);
  if (_modalQueue.length > 50) _modalQueue.shift();  // กันคิวบวมผิดปกติ
  updateModalQueueBadge();
  processModalQueue();
}

// มี modal ใบใดเปิดค้างอยู่จริงบนจอไหม (เช็คจาก DOM — กัน flag หลุดแล้วเด้งทับ)
// เช็คทุก .modal ในหน้า ไม่ใช่แค่ exit-modal/unknown-modal — กันรถเข้าเด้ง popup ซ้อนทับ
// modal อื่นที่ staff เปิดค้างอยู่ (เช่น กำลังแก้สมาชิก/ตราประทับ/แจ้งซ่อม ฯลฯ)
function _anyModalOpen() {
  return !!document.querySelector(".modal.open");
}

// เฝ้าดูทุก modal ในหน้า — พอโมดัลไหนถูกปิด (เอา class "open" ออก) ให้ลองเด้งคิว ANPR ที่
// อาจค้างอยู่ทันที (เผื่อ staff ปิด modal อื่นที่บังคิวไว้ตอนรถเข้า) เรียกครั้งเดียวตอน bootstrap
function watchModalsForQueue() {
  const observer = new MutationObserver(muts => {
    for (const m of muts) {
      const el = m.target;
      if (el.classList.contains("modal") && !el.classList.contains("open")) {
        processModalQueue();
        break;
      }
    }
  });
  document.querySelectorAll(".modal").forEach(el => {
    observer.observe(el, { attributes: true, attributeFilter: ["class"] });
  });
}

// เด้งใบถัดไปในคิว (ถ้ายังไม่มี modal เปิดอยู่ — เช็คทั้ง flag และ DOM จริง)
function processModalQueue() {
  if (_modalActive || _anyModalOpen()) return;   // มีใบเปิดค้าง → ห้ามเด้งทับเด็ดขาด
  const ev = _modalQueue.shift();
  updateModalQueueBadge();
  if (!ev) { _activeModalKey = null; return; }
  const kind = _modalKind(ev);
  if (!kind) { processModalQueue(); return; }
  _modalActive = true;
  _activeModalKey = _modalKey(ev);
  if (kind === "exit") showExitModal(ev);
  else showUnknownModal(ev);
}

// เปิด Exit Modal จากงาน รปภ. (แตะบัตร/กรอกเอง) ให้ใช้ล็อกคิวเดียวกัน —
// ถ้ามี modal อื่นเปิดอยู่ ให้เข้าคิวหน้าสุด (ไม่เด้งทับจนหลุด)
function presentExitModal(ev) {
  if (_modalActive || _anyModalOpen()) {
    _modalQueue.unshift(ev);
    updateModalQueueBadge();
    return;
  }
  _modalActive = true;
  _activeModalKey = _modalKey(ev);
  showExitModal(ev);
}

// modal ปิดแล้ว (รปภ. ทำ action เสร็จ) → ปลดล็อก + เด้งคิวถัดไปหลังหน่วงเล็กน้อย
function modalDone() {
  if (!_modalActive && !_activeModalKey) return;   // กันเรียกซ้ำ
  _modalActive = false;
  _activeModalKey = null;
  setTimeout(processModalQueue, MODAL_QUEUE_DELAY);
}

// modal เปิดไม่สำเร็จ (เช่นโหลด quote ช้า/พลาด) → "ไม่ทิ้งคัน" ใส่กลับหน้าคิวลองใหม่
// (กันอาการรถหายจากคิว — รปภ. จะได้ไม่พลาดคันไหน)
function _modalFailed(ev) {
  _modalActive = false;
  _activeModalKey = null;
  ev._retry = (ev._retry || 0) + 1;
  if (ev._retry <= 3) {
    _modalQueue.unshift(ev);
    updateModalQueueBadge();
    toast("โหลดข้อมูลช้า — กำลังลองใหม่…", "warn");
    setTimeout(processModalQueue, 800);
  } else {
    toast(`ข้าม ${ev.license_plate || "คันนี้"} (โหลดไม่สำเร็จ 3 ครั้ง)`, "error");
    setTimeout(processModalQueue, 300);
  }
}

// VIP/Member flash — โชว์เจ้าของ/ทะเบียน/ห้อง วาบขึ้นแล้วจางหาย (VIP/Member ไม่เด้ง modal)
let _vipFlashTimer = null;
function showVipFlash(ev) {
  const el = document.getElementById("vip-flash");
  if (!el) return;
  const isVip = ev.member_level === "vip";
  const dir = (ev.direction === "out" || (ev.camera_key || "").includes("exit")) ? "ขาออก" : "ขาเข้า";
  const owner = ev.owner_name || (isVip ? "สมาชิก VIP" : "สมาชิก");
  const room = ev.room ? ` · ห้อง ${ev.room}` : "";
  const label = isVip ? "🌟 VIP" : "✅ Member";
  el.innerHTML =
    `<div class="vip-flash-title">${label} ${dir} — เชิญผ่าน</div>` +
    `<div class="vip-flash-owner">${owner}${room}</div>` +
    `<div class="vip-flash-plate">${ev.license_plate || ""}</div>`;
  el.classList.remove("show");
  void el.offsetWidth;               // restart transition
  el.classList.add("show");
  clearTimeout(_vipFlashTimer);
  _vipFlashTimer = setTimeout(() => el.classList.remove("show"), 3500);
}

// ป้ายบอกจำนวนคันที่รอคิวเด้ง modal
function updateModalQueueBadge() {
  const el = document.getElementById("modal-queue-badge");
  if (!el) return;
  const n = _modalQueue.length;
  el.textContent = n ? `⏳ รอคิว ${n} คัน` : "";
  el.style.display = n ? "" : "none";
}

// ============================================================
// ตั้งค่าระบบรีเซ็ต + Backup/กู้คืน (admin)
// ============================================================
async function loadResetView() { await renderBackups(); }

async function renderBackups() {
  const body = document.getElementById("backups-body");
  if (!body) return;
  try {
    const d = await api("/api/admin/maintenance/backups").then(r => r.json());
    const items = d.items || [];
    body.innerHTML = items.length ? items.map(b => `<tr>
      <td style="font-family:monospace;font-size:12px">${b.name}</td>
      <td>${b.modified}</td>
      <td>${(b.size / 1024).toFixed(0)} KB</td>
      <td>
        <button class="btn btn-secondary btn-sm" onclick="downloadBackup('${b.name}')">⬇️ ดาวน์โหลด</button>
        <button class="btn btn-danger btn-sm" onclick="restoreBackup('${b.name}')">↩️ กู้คืน</button>
      </td>
    </tr>`).join("") : `<tr><td colspan="4" class="muted" style="text-align:center">— ยังไม่มี backup —</td></tr>`;
  } catch (e) {
    body.innerHTML = `<tr><td colspan="4" class="muted" style="text-align:center">โหลดไม่สำเร็จ</td></tr>`;
  }
}

async function manualBackup() {
  toast("กำลังสำรองข้อมูล...", "info");
  try {
    const res = await api("/api/admin/maintenance/backup", { method: "POST" });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || ("HTTP " + res.status));
    toast(`สำรองสำเร็จ: ${d.name} (${(d.size / 1024).toFixed(0)} KB)`, "success");
    renderBackups();
  } catch (e) { toast("สำรองไม่สำเร็จ: " + e.message, "error"); }
}

async function downloadBackup(name) {
  try {
    const res = await api(`/api/admin/maintenance/backups/${encodeURIComponent(name)}/download`);
    if (!res.ok) throw new Error("HTTP " + res.status);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = name; a.click();
    URL.revokeObjectURL(url);
  } catch (e) { toast("ดาวน์โหลดไม่สำเร็จ: " + e.message, "error"); }
}

async function confirmReset(scope, label) {
  if (!confirm(`ยืนยัน "${label}" ?\n\nระบบจะสำรองข้อมูล (.db) อัตโนมัติก่อน แล้วจึงลบ\nถ้าสำรองไม่สำเร็จจะไม่รีเซ็ต · กู้คืนได้จากรายการ Backup`)) return;
  if (scope === "reuse") {
    const t = prompt('ปุ่มนี้ลบข้อมูลจำนวนมาก — พิมพ์  RESET  เพื่อยืนยัน');
    if ((t || "").trim().toUpperCase() !== "RESET") { toast("ยกเลิกการรีเซ็ต", "warn"); return; }
  }
  toast("กำลังสำรอง + รีเซ็ต...", "info");
  try {
    const res = await api("/api/admin/maintenance/reset", {
      method: "POST", body: JSON.stringify({ scope, confirm: true }),
    });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || ("HTTP " + res.status));
    const cleared = Object.entries(d.cleared || {}).map(([k, v]) => `${k}=${v}`).join(", ");
    toast(`${label} สำเร็จ ✅ ${cleared ? "(" + cleared + ")" : ""} · backup: ${d.backup.name}`, "success");
    renderBackups();
    if (typeof loadStats === "function") loadStats();
  } catch (e) {
    toast(`รีเซ็ตไม่สำเร็จ — ข้อมูลไม่ถูกแตะ: ${e.message}`, "error");
  }
}

async function restoreBackup(name) {
  if (!confirm(`กู้คืนจาก "${name}" ?\n\nข้อมูลปัจจุบันจะถูกเขียนทับด้วย backup นี้\n(ระบบสำรองสถานะปัจจุบันไว้ก่อนกู้คืน เผื่อกู้ผิดไฟล์)`)) return;
  const t = prompt('พิมพ์  RESTORE  เพื่อยืนยันการกู้คืน');
  if ((t || "").trim().toUpperCase() !== "RESTORE") { toast("ยกเลิกการกู้คืน", "warn"); return; }
  toast("กำลังกู้คืน...", "info");
  try {
    const res = await api("/api/admin/maintenance/restore", {
      method: "POST", body: JSON.stringify({ name }),
    });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || ("HTTP " + res.status));
    toast(`กู้คืนสำเร็จจาก ${d.restored} ✅ — กำลังรีเฟรชหน้า...`, "success");
    setTimeout(() => location.reload(), 1600);
  } catch (e) { toast("กู้คืนไม่สำเร็จ: " + e.message, "error"); }
}

// ---------- WebSocket ----------
function connectWS() {
  const token = getToken();
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws?token=${encodeURIComponent(token)}`);
  const wsDot = document.getElementById("ws-status");
  ws.onopen = () => wsDot.dataset.state = "connected";
  ws.onclose = () => {
    wsDot.dataset.state = "disconnected";
    setTimeout(connectWS, 3000);
  };
  ws.onmessage = (m) => {
    try {
      const msg = JSON.parse(m.data);
      if (msg.type === "anpr_event") {
        const ev = msg.data;
        setOverlay(ev.camera_key, ev);
        addFeedItem(ev, true);
        refreshSnap(ev.camera_key);
        if (CURRENT_USER && CURRENT_USER.role === "admin") loadStats();
        if (document.getElementById("view-history").classList.contains("active")) loadHistory();
        if (document.getElementById("view-parking").classList.contains("active")) loadParkingInside();
        if (document.getElementById("view-reports").classList.contains("active")) loadLatestSnaps();

        // Modal เด้งเฉพาะฝั่งพนักงาน (user) — และ "ไม่เด้ง" ถ้าเป็นงาน รปภ. (ev.manual)
        // เพราะมอเตอร์ไซค์ รปภ. กรอกเอง/แตะบัตร (กล้องอ่านป้ายไม่ได้) จะจัดการเอง
        // เข้าคิวแทนการเด้งทันที → รถเข้ารัวๆ จะเด้งทีละใบ ไม่ซ้อนกันจนหลุด
        if (CURRENT_USER && CURRENT_USER.role === "user" && !ev.manual) {
          // VIP / Member (allow-list) → ไม่เด้ง modal แต่โชว์ flash เจ้าของ/ห้อง วาบแล้วหาย
          if ((ev.member_level === "vip" || ev.member_level === "member") && ev.list_status === "allowed") {
            showVipFlash(ev);
          }
          enqueueModal(ev);   // VIP/Member จะไม่เข้าคิว (_modalKind = null) — เฉพาะรถอื่นถึงเด้ง
        }
      }
    } catch (e) { console.error(e); }
  };
}

// ---------- History ----------
async function loadHistory() {
  const params = new URLSearchParams();
  const v = id => document.getElementById(id).value;
  if (v("f-plate"))  params.set("license_plate", v("f-plate"));
  if (v("f-member")) params.set("member_type", v("f-member"));
  if (v("f-start"))  params.set("start", v("f-start"));
  if (v("f-end"))    params.set("end", v("f-end"));
  params.set("limit", "300");

  _historyData = await api(`/api/events/sessions?${params}`).then(r => r.json());
  renderHistory();
}

let _historyData = [];   // ผลลัพธ์รอบล่าสุด — เก็บไว้ให้ filter ประเภทรถทำงานฝั่ง client
                          // ได้เลย ไม่ต้องยิง API ใหม่ทุกครั้งที่เปลี่ยน select

function renderHistory() {
  const tbody = document.getElementById("history-body");
  const vf = document.getElementById("f-vehicle")?.value || "";
  const rows = vf ? _historyData.filter(s => s.vehicle_type === vf) : _historyData.slice();

  // นับรวมและแยกตามประเภทรถ (นับหลังกรองแล้ว — ตรงกับสิ่งที่โชว์บนตาราง)
  const total = rows.length;
  const carN = rows.filter(s => s.vehicle_type !== "motorcycle").length;
  const mcN = rows.filter(s => s.vehicle_type === "motorcycle").length;
  const pill = document.getElementById("history-count-pill");
  const carPill = document.getElementById("history-count-car");
  const mcPill = document.getElementById("history-count-mc");
  if (pill) pill.textContent = `${total} รายการ`;
  if (carPill) carPill.textContent = `🚗 ${carN}`;
  if (mcPill) mcPill.textContent = `🏍️ ${mcN}`;

  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted" style="text-align:center">ไม่พบข้อมูล</td></tr>`;
    return;
  }
  const isAdmin = CURRENT_USER && CURRENT_USER.role === "admin";
  tbody.innerHTML = rows.map(s => {
    const dur = s.duration_min != null ? fmtDuration(s.duration_min) : "—";
    // ✏️ แก้ทะเบียน (admin) — แก้ที่ event ขาเข้าก่อน ไม่มีค่อยใช้ขาออก
    const editId = s.entry_id || s.exit_id;
    const editBtn = (isAdmin && editId)
      ? ` <button class="row-edit-plate" title="แก้ทะเบียน (กล้องอ่านผิด)" onclick="editEventPlate(${editId}, '${(s.license_plate || '').replace(/'/g, "\\'")}')">✏️</button>`
      : "";
    const entryImgs = s.entry_snapshot || s.entry_plate_img
      ? thumbsHtml(s.entry_snapshot, s.entry_plate_img) : "—";
    const exitImgs = s.exit_snapshot || s.exit_plate_img
      ? thumbsHtml(s.exit_snapshot, s.exit_plate_img) : "—";
    return `<tr>
      <td>${s.entry_time ? fmtDateTimeDMY(s.entry_time) : "—"}</td>
      <td>${s.exit_time ? fmtDateTimeDMY(s.exit_time) : '<span class="muted">ยังจอดอยู่</span>'}</td>
      <td><b>${s.license_plate}</b>${editBtn}</td>
      <td>${memberLevelLabel(s.member_level)}</td>
      <td>${vehicleTypeLabel(s.vehicle_type)}</td>
      <td>${dur}</td>
      <td>${badgeForStatus(s.list_status)}</td>
      <td><div class="hist-img-pair">
        <div class="hist-img-col"><span class="hist-img-tag">เข้า</span>${entryImgs}</div>
        <div class="hist-img-col"><span class="hist-img-tag">ออก</span>${exitImgs}</div>
      </div></td>
    </tr>`;
  }).join("");
}
// แก้ป้ายทะเบียนของ event (กล้องอ่านผิด) — ข้อ 8
async function editEventPlate(id, current) {
  const v = prompt("แก้ป้ายทะเบียน (กรณีกล้องอ่านผิด):", current || "");
  if (v === null) return;
  const plate = v.trim();
  if (!plate) { toast("กรุณากรอกทะเบียน", "error"); return; }
  try {
    const res = await api(`/api/events/${id}/plate`, {
      method: "PATCH",
      body: JSON.stringify({ license_plate: plate }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
    toast(`แก้เป็น ${data.license_plate} (${data.list_status}) แล้ว`, "success");
    loadHistory();
  } catch (e) { toast("แก้ไม่สำเร็จ: " + e.message, "error"); }
}

// ===== Equipment / Repair log (ข้อ 8) =====
const EQ_SEV = { low: "ต่ำ", medium: "กลาง", high: "สูง" };
const EQ_SEV_COLOR = { low: "var(--text-dim)", medium: "var(--warn)", high: "var(--danger)" };

async function loadEquipment() {
  const st = document.getElementById("eq-filter-status")?.value || "";
  const url = "/api/equipment" + (st ? `?status=${st}` : "");
  try {
    const rows = await api(url).then(r => r.json());
    const tbody = document.getElementById("equipment-body");
    const isAdmin = CURRENT_USER && CURRENT_USER.role === "admin";
    tbody.innerHTML = rows.map(r => {
      const sevBadge = `<span class="badge" style="color:${EQ_SEV_COLOR[r.severity] || ''}">${EQ_SEV[r.severity] || r.severity}</span>`;
      const statusBadge = r.status === "fixed"
        ? '<span class="badge badge-allow">✅ ซ่อมแล้ว</span>'
        : '<span class="badge badge-block">🔴 ค้างอยู่</span>';
      const toggleBtn = r.status === "fixed"
        ? `<button class="btn btn-secondary btn-sm" onclick="setEquipmentStatus(${r.id},'open')">เปิดใหม่</button>`
        : `<button class="btn btn-primary btn-sm" onclick="setEquipmentStatus(${r.id},'fixed')">✓ ซ่อมแล้ว</button>`;
      const delBtn = isAdmin
        ? ` <button class="btn btn-danger btn-sm" onclick="delEquipment(${r.id})">🗑️</button>` : "";
      return `<tr>
        <td>${fmtDateTimeDMY(r.created_at)}</td>
        <td>${r.device}</td>
        <td>${r.title}${r.note ? `<div class="muted" style="font-size:12px">${r.note}</div>` : ""}</td>
        <td>${sevBadge}</td>
        <td>${r.reported_by || "—"}</td>
        <td>${statusBadge}</td>
        <td>${toggleBtn}${delBtn}</td>
      </tr>`;
    }).join("") || `<tr><td colspan="7" style="text-align:center;padding:30px;color:var(--text-dim)">ไม่มีรายการ</td></tr>`;
  } catch (e) { toast("โหลดรายการแจ้งซ่อมไม่สำเร็จ: " + e.message, "error"); }
}

function openEquipmentModal() {
  document.getElementById("eq-title").value = "";
  document.getElementById("eq-note").value = "";
  document.getElementById("eq-severity").value = "medium";
  document.getElementById("equipment-modal").classList.add("open");
}
function closeEquipmentModal() {
  document.getElementById("equipment-modal").classList.remove("open");
}

async function submitEquipment() {
  const device = document.getElementById("eq-device").value;
  const title = document.getElementById("eq-title").value.trim();
  const severity = document.getElementById("eq-severity").value;
  const note = document.getElementById("eq-note").value.trim();
  if (!title) { toast("กรอกอาการก่อน", "error"); return; }
  try {
    const res = await api("/api/equipment", {
      method: "POST",
      body: JSON.stringify({ device, title, severity, note }),
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    toast("บันทึกการแจ้งซ่อมแล้ว", "success");
    closeEquipmentModal();
    loadEquipment();
  } catch (e) { toast("บันทึกไม่สำเร็จ: " + e.message, "error"); }
}

async function setEquipmentStatus(id, status) {
  try {
    const res = await api(`/api/equipment/${id}/status?status=${status}`, { method: "PATCH" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    loadEquipment();
  } catch (e) { toast("อัปเดตไม่สำเร็จ: " + e.message, "error"); }
}

async function delEquipment(id) {
  if (!confirm("ลบรายการนี้?")) return;
  try {
    const res = await api(`/api/equipment/${id}`, { method: "DELETE" });
    if (!res.ok && res.status !== 204) throw new Error("HTTP " + res.status);
    loadEquipment();
  } catch (e) { toast("ลบไม่สำเร็จ: " + e.message, "error"); }
}

function clearFilter() {
  ["f-member","f-plate","f-start","f-end"].forEach(id =>
    document.getElementById(id).value = "");
  loadHistory();
}
function showImg(src) {
  document.getElementById("img-modal-img").src = src;
  document.getElementById("img-modal").classList.add("open");
}

// แสดงภาพคู่: close-up ป้าย + ภาพรถทั้งคัน (ข้อ 7)
function thumbsHtml(scene, plate) {
  const imgs = [];
  if (plate) imgs.push(`<img class="thumb thumb-plate" title="ภาพป้าย (close-up)" src="${plate}" onclick="showImg('${plate}')" />`);
  if (scene) imgs.push(`<img class="thumb" title="ภาพรถ" src="${scene}" onclick="showImg('${scene}')" />`);
  return imgs.length ? `<div class="thumb-pair">${imgs.join("")}</div>` : "—";
}

// ---------- Parking inside (รถในลาน + กรองระดับ/ประเภท) ----------
let _parkingData = [];

const PK_LEVEL_BADGE = {
  vip:     '<span class="badge badge-allow" style="background:rgba(245,166,35,.15);color:var(--gold)">VIP</span>',
  member:  '<span class="badge badge-unknown">Member</span>',
  visitor: '<span class="badge badge-unknown">Visitor</span>',
};

async function loadParkingInside() {
  _parkingData = await api("/api/parking/inside").then(r => r.json());
  renderParking();
}

function renderParking() {
  const v = id => document.getElementById(id)?.value || "";
  const lv = v("pk-filter-level"), ty = v("pk-filter-type");
  const q = v("pk-search").trim().toLowerCase();

  let rows = _parkingData.slice();
  if (lv) rows = rows.filter(r => (r.member_level || "visitor") === lv);
  if (ty) rows = rows.filter(r => r.vehicle_type === ty);
  if (q) rows = rows.filter(r =>
    (r.license_plate || "").toLowerCase().includes(q) ||
    (r.owner_name || "").toLowerCase().includes(q));

  const pill = document.getElementById("inside-count-pill");
  if (pill) pill.textContent = `${rows.length} คัน`;
  // แยกนับตามประเภทรถให้ admin เห็นภาพรวม (นับหลังกรองแล้ว — สะท้อนสิ่งที่โชว์บนตารางจริง)
  const carCount = rows.filter(r => r.vehicle_type !== "motorcycle").length;
  const mcCount = rows.filter(r => r.vehicle_type === "motorcycle").length;
  const carPill = document.getElementById("inside-count-car");
  const mcPill = document.getElementById("inside-count-mc");
  if (carPill) carPill.textContent = `🚗 ${carCount}`;
  if (mcPill) mcPill.textContent = `🏍️ ${mcCount}`;

  const tbody = document.getElementById("parking-body");
  const now = Date.now();
  tbody.innerHTML = rows.map(r => {
    const enter = new Date(r.entered_at);
    const mins = Math.floor((now - enter.getTime()) / 60000);
    const hrs = Math.floor(mins / 60);
    const duration = hrs ? `${hrs} ชม. ${mins % 60} นาที` : `${mins} นาที`;
    const typeIcon = r.vehicle_type === "motorcycle" ? "จยย." : "รถยนต์";
    const levelBadge = PK_LEVEL_BADGE[r.member_level] || PK_LEVEL_BADGE.visitor;
    return `<tr>
      <td><b>${r.license_plate}</b></td>
      <td>${typeIcon}</td>
      <td>${levelBadge}</td>
      <td>${r.owner_name || '<span class="muted">—</span>'}</td>
      <td>${r.camera_name}</td>
      <td>${fmtDateTimeDMY(r.entered_at)}</td>
      <td>${duration}</td>
      <td><span class="badge badge-allow">🅿️ จอดอยู่</span></td>
      <td>${r.snapshot_path
        ? `<img class="thumb" src="${r.snapshot_path}" onclick="showImg('${r.snapshot_path}')" />`
        : "—"}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="9" style="text-align:center; padding:30px; color:var(--text-dim)">ไม่มีรถจอดในลานตามเงื่อนไข</td></tr>`;
}

// ---------- Plate CRUD ----------
let editingPlateId = null;

async function loadPlates() {
  const filter = document.getElementById("plate-filter").value;
  const vfilter = document.getElementById("plate-filter-vehicle")?.value || "";
  const search = document.getElementById("plate-search").value;
  const params = new URLSearchParams();
  if (filter) params.set("list_type", filter);
  if (vfilter) params.set("vehicle_type", vfilter);
  if (search) params.set("search", search);
  const data = await api(`/api/plates?${params}`).then(r => r.json());

  // นับรวม + แยกประเภทรถ (ในผลลัพธ์ที่ backend ส่งกลับหลังกรองแล้ว)
  const carN = data.filter(p => p.vehicle_type !== "motorcycle").length;
  const mcN = data.filter(p => p.vehicle_type === "motorcycle").length;
  const pill = document.getElementById("plates-count-pill");
  const carPill = document.getElementById("plates-count-car");
  const mcPill = document.getElementById("plates-count-mc");
  if (pill) pill.textContent = `${data.length} รายการ`;
  if (carPill) carPill.textContent = `🚗 ${carN}`;
  if (mcPill) mcPill.textContent = `🏍️ ${mcN}`;

  const tbody = document.getElementById("plate-body");
  tbody.innerHTML = data.map(p => {
    const t = fmtDateTimeDMY(p.created_at);
    const validTo = fmtDateDMY(p.valid_to);
    const badge = p.list_type === "allow"
      ? '<span class="badge badge-allow">Allow</span>'
      : '<span class="badge badge-block">Block</span>';
    const memberBadge = ({
      vip:     '<span class="badge badge-allow" style="background:rgba(245,166,35,.12);color:var(--gold);border-color:rgba(245,166,35,.2)">VIP</span>',
      member:  '<span class="badge badge-unknown">Member</span>',
      visitor: '<span class="badge badge-unknown">Visitor</span>',
    })[p.member_type] || "—";
    const vehIcon = p.vehicle_type === "motorcycle" ? "🏍️ มอเตอร์ไซค์"
                  : p.vehicle_type === "car" ? "🚗 รถยนต์"
                  : '<span class="muted">—</span>';
    return `<tr>
      <td><b>${p.license_plate}</b></td>
      <td>${vehIcon}</td>
      <td>${badge}</td>
      <td>${memberBadge}</td>
      <td>${p.owner_name || "—"}</td>
      <td>${p.phone || "—"}</td>
      <td>${p.note || "—"}</td>
      <td>${validTo}</td>
      <td>${t}</td>
      <td>
        <button class="btn btn-secondary btn-sm" onclick="editPlate(${p.id})">✏️</button>
        <button class="btn btn-danger btn-sm" onclick="delPlate(${p.id})">🗑️</button>
      </td>
    </tr>`;
  }).join("") || `<tr><td colspan="10" style="text-align:center; padding:30px; color:var(--text-dim)">ยังไม่มีรายการ</td></tr>`;
}

function openPlateModal(plate = null) {
  editingPlateId = plate ? plate.id : null;
  document.getElementById("plate-modal-title").textContent =
    plate ? "แก้ไขป้ายทะเบียน" : "เพิ่มป้ายทะเบียน";
  document.getElementById("m-plate").value = plate?.license_plate || "";
  document.getElementById("m-type").value  = plate?.list_type || "allow";
  document.getElementById("m-member").value = plate?.member_type || "member";
  document.getElementById("m-owner").value = plate?.owner_name || "";
  document.getElementById("m-phone").value = plate?.phone || "";
  document.getElementById("m-note").value  = plate?.note || "";
  document.getElementById("m-from").value  = plate?.valid_from ? plate.valid_from.slice(0,16) : "";
  document.getElementById("m-to").value    = plate?.valid_to   ? plate.valid_to.slice(0,16)   : "";
  document.getElementById("plate-modal").classList.add("open");
}
function closePlateModal() {
  document.getElementById("plate-modal").classList.remove("open");
  editingPlateId = null;
}
async function editPlate(id) {
  const p = await api(`/api/plates/${id}`).then(r => r.json());
  openPlateModal(p);
}
async function submitPlateModal() {
  const plate = document.getElementById("m-plate").value.trim();
  if (!plate) { toast("กรุณากรอกป้ายทะเบียน", "error"); return; }
  const payload = {
    license_plate: plate,
    list_type: document.getElementById("m-type").value,
    member_type: document.getElementById("m-member").value,
    owner_name: document.getElementById("m-owner").value || null,
    phone: document.getElementById("m-phone").value || null,
    note: document.getElementById("m-note").value || null,
    valid_from: document.getElementById("m-from").value || null,
    valid_to: document.getElementById("m-to").value || null,
  };
  try {
    const url = editingPlateId ? `/api/plates/${editingPlateId}` : "/api/plates";
    const method = editingPlateId ? "PUT" : "POST";
    const res = await api(url, { method, body: JSON.stringify(payload) });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "บันทึกไม่สำเร็จ");
    }
    toast(editingPlateId ? "แก้ไขสำเร็จ" : "เพิ่มสำเร็จ", "success");
    closePlateModal();
    loadPlates();
  } catch (e) { toast(e.message, "error"); }
}
async function delPlate(id) {
  if (!confirm("ยืนยันลบ?")) return;
  const res = await api("/api/plates/" + id, { method: "DELETE" });
  if (res.ok) { toast("ลบสำเร็จ", "success"); loadPlates(); }
  else toast("ลบไม่สำเร็จ", "error");
}

// ============================================================
// EXIT MODAL
// ============================================================
let _exitQuoteData = null;
let _exitEventKey = null;
let _hasStamp = false;          // มีตราประทับไหม → ส่วนลด

function fmtDateTimeTH(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yy = d.getFullYear() + 543;
  const hh = String(d.getHours()).padStart(2, "0");
  const mn = String(d.getMinutes()).padStart(2, "0");
  const ss = String(d.getSeconds()).padStart(2, "0");
  return `${dd}/${mm}/${yy} ${hh}:${mn}:${ss}`;
}

// รูปแบบวันที่บนสลิป: dd/mm/yyyy HH:MM:ss (ปี ค.ศ. ตาม Requirement)
function fmtSlipDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  const p = (n) => String(n).padStart(2, "0");
  return `${p(d.getDate())}/${p(d.getMonth() + 1)}/${d.getFullYear()} ` +
         `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

// รูปแบบวันที่สำหรับตาราง: dd-mm-yyyy (ปี ค.ศ.)
function fmtDateDMY(val) {
  if (!val) return "—";
  // กรณีเป็นสตริง YYYY-MM-DD (จาก SQLite date()) — แยกตรงๆ กันปัญหา timezone
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(val));
  if (m) return `${m[3]}-${m[2]}-${m[1]}`;
  const d = new Date(val);
  if (isNaN(d)) return String(val);
  const p = (n) => String(n).padStart(2, "0");
  return `${p(d.getDate())}-${p(d.getMonth() + 1)}-${d.getFullYear()}`;
}

// วันที่ + เวลา สำหรับตาราง: dd-mm-yyyy HH:MM:ss (ปี ค.ศ.)
function fmtDateTimeDMY(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d)) return String(iso);
  const p = (n) => String(n).padStart(2, "0");
  return `${p(d.getDate())}-${p(d.getMonth() + 1)}-${d.getFullYear()} ` +
         `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function memberLevelLabel(level) {
  const m = { vip: "🌟 VIP", member: "👤 Member", visitor: "🚶 Visitor" };
  return m[level] || level;
}

function vehicleTypeLabel(vt) {
  return vt === "motorcycle" ? "🏍️ มอเตอร์ไซค์" : "🚗 รถยนต์";
}

async function showExitModal(ev) {
  try {
    // โหลด quote + discount config ขนานกัน
    const [q, dc] = await Promise.all([
      api(`/api/cashier/quote?event_id=${ev.id}`).then(r => r.json()),
      api("/api/settings/discount").then(r => r.json()).catch(() => ({})),
    ]);
    _discountConfig = dc;
    _exitQuoteData = q;
    // _exitEventKey = กล้องที่จับได้ (ใช้เปิดไม้กั้นกล้องนั้น ๆ — entry/exit ตามจริง)
    _exitEventKey = ev.camera_key;

    // รอบจอดนี้เก็บเงินไปแล้ว (event/ป้ายเดิมโผล่ซ้ำ) → ไม่เด้งคิดเงินซ้ำ แจ้งเลขสลิปเดิมแทน
    if (q.already_settled) {
      toast(`${q.plate} เก็บเงินแล้ว (สลิป ${q.settled_slip_no}) — ไม่เก็บซ้ำ`, "warn");
      _exitQuoteData = null;
      modalDone();
      return;
    }
    // สมาชิก VIP/Member → ไม่ต้องคิดเงิน ไม่ว่า event มาจากกล้องหรือ รปภ. กรอกมือ/แตะบัตร
    // (ฝั่งกล้องปกติถูกกรองที่ _modalKind ไปแล้ว — ทางนี้กันทางที่ไม่ผ่านตัวกรองนั้น)
    if (q.member_free) {
      toast(`${q.plate} สมาชิก — ไม่ต้องเก็บเงิน`, "success");
      try { await exitOpenGate(); } catch (e) { console.warn("gate failed:", e); }
      _exitQuoteData = null;
      modalDone();
      return;
    }

    // แสดงในหัว modal ว่ากดเปิดไม้กั้นแล้วจะเปิดกล้องไหน
    const camInfo = document.getElementById("em-cam-info");
    if (camInfo) {
      const camName = _camLabel(ev.camera_key) + (ev.camera_name ? ` (${ev.camera_name})` : "");
      camInfo.textContent = `📷 ${camName}`;
      camInfo.title = `ไม้กั้นที่จะเปิด: ${ev.camera_key}`;
    }

    // ----- 2 รูปเทียบกัน: ตอนเข้า | ตอนออก -----
    const entrySnap = document.getElementById("em-entry-snap");
    const exitSnap = document.getElementById("em-exit-snap");
    // ภาพ panorama ความละเอียดสูงก่อน (ชัด ไม่แตก) — closeup จิ๋วเป็น fallback
    const entryImg = q.entry?.snapshot_path || q.entry?.plate_image_path;
    const exitImg = q.exit?.snapshot_path || q.exit?.plate_image_path;
    entrySnap.src = entryImg || "";
    entrySnap.style.display = entryImg ? "block" : "none";
    exitSnap.src = exitImg || "";
    exitSnap.style.display = exitImg ? "block" : "none";

    // ----- badge เปรียบเทียบทะเบียนเข้า-ออก -----
    const matchEl = document.getElementById("em-plate-match");
    if (q.entry) {
      matchEl.textContent = "✓ ทะเบียนตรงกัน";
      matchEl.className = "plate-match-badge match";
    } else {
      matchEl.textContent = "⚠ ไม่พบทะเบียนตอนเข้า";
      matchEl.className = "plate-match-badge mismatch";
    }
    // ต่อท้าย % ความมั่นใจ ANPR (ถ้ามี) — ต่ำกว่าเกณฑ์ทำให้ badge แดง
    const conf = q.confidence;
    if (conf && conf.min != null) {
      matchEl.textContent += ` · มั่นใจ ${conf.min}%`;
      if (conf.low) matchEl.className = "plate-match-badge mismatch";
    }

    document.getElementById("em-plate-text").textContent = q.plate || "—";
    document.getElementById("em-entry-time").textContent =
      q.entry ? fmtDateTimeTH(q.entry.time) : "ไม่พบข้อมูลเข้า";
    document.getElementById("em-exit-time").textContent = fmtDateTimeTH(q.exit.time);

    const h = Math.floor(q.duration_min / 60);
    const mn = q.duration_min % 60;
    document.getElementById("em-duration").textContent =
      h ? `${h} ชม. ${mn} นาที (${q.duration_min} นาที)` : `${mn} นาที`;

    const feeEl = document.getElementById("em-fee");
    feeEl.textContent = `${q.fee.toFixed(0)} บาท`;

    // ตราประทับ: default = "ไม่มีตราประทับ" (ตรา 01 = ฟรี 30 นาที) — visitor มีตราอื่นค่อยเปลี่ยน
    await populateStampDropdown(null);
    const defStamp = _stampCache.find(s => s.code === "01") ? "01" : (_stampCache[0]?.code || "");
    document.getElementById("em-stamp-select").value = defStamp;
    document.getElementById("em-received").value = "";
    onStampChange();   // คิดส่วนลดจากตรา default (ฟรี 30 นาที) แล้วอัปเดตยอดสุทธิ

    // low-confidence warning — ANPR อ่านป้ายไม่ชัด (มักเกิดตอนฝนตก/แสงน้อย)
    let breakdownHtml = "";
    if (q.confidence && q.confidence.low) {
      breakdownHtml += `<div class="overdue-warning">
        🌧️ <span><b>อ่านป้ายไม่ชัด — ความมั่นใจ ${q.confidence.min}% (ต่ำกว่าเกณฑ์ ${q.confidence.threshold}%)</b><br>
        กรุณาตรวจสอบทะเบียนจากรูปให้ตรงก่อนเก็บเงิน/เปิดไม้กั้น
        </span>
      </div>`;
    }
    // long-stay warning — จอดข้ามวัน/นานผิดปกติ มักเกิดจากจับเวลาเข้าผิด (entry วันนี้ขาด)
    if (q.long_stay) {
      breakdownHtml += `<div class="overdue-warning">
        🌙 <span><b>เวลาจอดนานผิดปกติ (${Math.floor(q.duration_min / 60)} ชม.) — อาจจับเวลาเข้าผิด</b><br>
        ตรวจ "เวลาเข้า" กับรูปให้ตรงก่อนเก็บเงิน ถ้าไม่ใช่รถข้ามคืนจริงให้เก็บตามจริง
        </span>
      </div>`;
    }
    // overdue warning — ถ้าเป็นสมาชิกค้างจ่าย ตู้คิดราคา visitor
    if (q.overdue) {
      breakdownHtml += `<div class="overdue-warning">
        ⚠️ <span><b>${q.overdue.message}</b><br>
        งวดล่าสุดที่ชำระ: <b>${q.overdue.paid_through || 'ยังไม่เคยชำระ'}</b> ·
        ค้าง <b>${q.overdue.months_overdue}</b> เดือน · ยอดค้าง <b>${Math.round(q.overdue.owed_amount).toLocaleString()}</b> บาท
        </span>
      </div>`;
    }
    breakdownHtml += (q.breakdown || []).map(b => `<div class="breakdown-row">• ${b}</div>`).join("");
    document.getElementById("em-breakdown").innerHTML = breakdownHtml;

    document.getElementById("unknown-modal").classList.remove("open");  // กันเปิดทับ
    document.getElementById("exit-modal").classList.add("open");
  } catch (e) {
    console.error("exit modal:", e);
    _modalFailed(ev);   // ไม่ทิ้งคัน → ใส่กลับคิวลองใหม่
  }
}

// ปุ่มกดเงินด่วน — เซ็ตค่า input "em-received" แล้วคำนวณเงินทอน
function setReceivedCash(amount) {
  const el = document.getElementById("em-received");
  el.value = amount === "" ? "" : String(amount);
  el.focus();
  updateExitChange();
}

// ----- Stamp dropdown + Manual discount -----
let _stampCache = [];   // cached list ของ active stamps

async function loadActiveStamps() {
  try {
    const res = await api("/api/admin/stamps?active_only=true");
    if (!res.ok) return [];
    return await res.json();
  } catch { return []; }
}

async function populateStampDropdown(selectedCode) {
  const sel = document.getElementById("em-stamp-select");
  if (!sel) return;
  if (!_stampCache.length) _stampCache = await loadActiveStamps();
  const fmtFree = h => (h >= 1 || h === 0) ? `${h} ชม.` : `${Math.round(h * 60)} นาที`;
  // option แรก = "ไม่ลดเวลา (จ่ายเต็ม)" เผื่อแคชเชียร์อยากไม่ให้ฟรีเลย — ต่างจากตรา "ไม่มีตราประทับ"
  sel.innerHTML = `<option value="">— ไม่ลดเวลา (จ่ายเต็ม) —</option>` +
    _stampCache.map(s => `<option value="${s.code}" ${s.code === selectedCode ? 'selected' : ''}>
      ${s.code} — ${s.short_name} (ฟรี ${fmtFree(s.free_hours || 0)})
    </option>`).join("");
}

// เลือกตราประทับ → คิด "ลดเวลาจอดตาม free_hours ของตรา" แล้วคำนวณส่วนลดเป็นเงิน
// (คิดเต็มเวลา แล้วหักเวลาฟรีของตราออกก่อนคิดค่าจอดใหม่ → ได้ส่วนลด = ค่าเต็ม − ค่าหลังหักเวลา)
function _stampDiscountAmount(stamp) {
  if (!stamp || !_exitQuoteData) return 0;
  const fullFee = _exitQuoteData.fee || 0;
  const rate = _exitQuoteHourlyRate();
  if (rate <= 0) return 0;
  const freeMin = (stamp.free_hours || 0) * 60;       // เวลาฟรีจากตรา (นาที)
  const dur = _exitQuoteData.duration_min || 0;
  const billable = Math.max(0, dur - freeMin);         // เวลาที่ต้องจ่ายจริงหลังหักฟรี
  const feeAfter = Math.ceil(billable / 60) * rate;    // ปัดชั่วโมงขึ้น
  return Math.max(0, Math.min(fullFee, fullFee - feeAfter));
}

function onStampChange() {
  const code = document.getElementById("em-stamp-select").value;
  const stamp = _stampCache.find(s => s.code === code);
  if (!stamp || !_exitQuoteData) {
    document.getElementById("em-discount-input").value = 0;
    updateExitChange();
    return;
  }
  const discount = _stampDiscountAmount(stamp);
  document.getElementById("em-discount-input").value = Math.round(discount);
  updateExitChange();
}

// หา hourly_rate ของกฎปัจจุบัน (เพื่อแปลง free_hours → เงิน)
// ใช้ค่าที่ quote ส่งมาก่อน — _pricingConfig จะโหลดเฉพาะตอน admin เปิดแท็บราคา
// (ถ้าพึ่ง _pricingConfig อย่างเดียว ฝั่งแคชเชียร์จะได้ rate=0 → ส่วนลด = ค่าจอดทั้งหมด)
function _exitQuoteHourlyRate() {
  const fromQuote = Number(_exitQuoteData?.hourly_rate);
  if (Number.isFinite(fromQuote) && fromQuote > 0) return fromQuote;
  const vt = _exitQuoteData?.vehicle_type || "car";
  const ml = _exitQuoteData?.member_level || "visitor";
  const rule = (_pricingConfig?.[vt] || {})[ml] || {};
  return Number(rule.hourly_rate || 0);
}

function onDiscountInput() { updateExitChange(); }

// คำนวณส่วนลด / ยอดสุทธิ / เงินทอน (รับค่าจาก discount input)
function updateExitChange() {
  const fee = _exitQuoteData?.fee || 0;
  let discount = parseFloat(document.getElementById("em-discount-input")?.value);
  if (!Number.isFinite(discount) || discount < 0) discount = 0;
  if (discount > fee) discount = fee;    // ส่วนลดเกินยอดไม่ได้
  const net = Math.max(0, fee - discount);
  const recv = parseFloat(document.getElementById("em-received")?.value) || 0;
  const change = recv - net;

  const netEl = document.getElementById("em-net");
  netEl.textContent = `${net.toFixed(0)} บาท`;
  netEl.style.color = net > 0 ? "var(--gold)" : "var(--success-2)";

  const changeEl = document.getElementById("em-change");
  changeEl.textContent = `${change.toFixed(0)} บาท`;
  changeEl.style.color = change < 0 ? "var(--danger)" : "var(--success-2)";
}

// เก็บข้อมูล stamp + discount ลงใน quote object (สำหรับ slip + collect)
function _captureExitFormData() {
  if (!_exitQuoteData) return;
  const fee = _exitQuoteData.fee || 0;
  let discount = parseFloat(document.getElementById("em-discount-input")?.value) || 0;
  if (discount < 0) discount = 0;
  if (discount > fee) discount = fee;
  const net = Math.max(0, fee - discount);
  const code = document.getElementById("em-stamp-select")?.value || null;
  const stamp = code ? _stampCache.find(s => s.code === code) : null;
  const recv = parseFloat(document.getElementById("em-received")?.value) || 0;

  _exitQuoteData.discount = discount;
  _exitQuoteData.net = net;
  _exitQuoteData.stamp_code = code;
  _exitQuoteData.stamp_name = stamp?.short_name || null;
  _exitQuoteData.stamp_full_name = stamp?.full_name || null;
  _exitQuoteData.received = recv;
  return { fee, discount, net, recv, stamp };
}

// พิมพ์ใบเสร็จ → เปิดไม้กั้นกล้องที่จับได้ → ปิด modal
// รับประกัน: ทำกระบวนการเสร็จ จะปิด modal เสมอ (แม้เกิด error)
async function exitPrintReceipt() {
  if (!_exitQuoteData) return;
  const v = _captureExitFormData();
  if (v.net > 0 && v.recv < v.net) {
    toast(`เงินรับ ${v.recv} บาท ไม่พอ — ต้องการ ${v.net} บาท`, "error");
    return;   // validation fail — modal ยังเปิดให้แก้
  }
  try {
    // เปิดไม้กั้นก่อน (รถรออยู่หน้าไม้กั้น เร่งด่วน) — ไม่ให้ window.print() ที่บล็อก
    // main thread มาหน่วงคำสั่งเปิดไม้กั้น แล้วค่อยพิมพ์ใบเสร็จเป็นงานรอง
    try { await exitOpenGate(); }
    catch (e) { console.warn("gate failed:", e); }
    try { await printSlip(); }
    catch (e) { console.warn("print failed:", e); }
  } finally {
    closeExitModal();          // ปิดเสมอ
  }
}

// dummy คงไว้กัน reference เก่า
function setStamp() {}

// ไม่พิมพ์ใบเสร็จ → เก็บเงินใน DB → เปิดไม้กั้น → ปิด modal
async function exitNoPrintAndOpen() {
  try {
    if (_exitQuoteData) {
      _captureExitFormData();
      // บันทึก transaction แม้ไม่พิมพ์ (admin จะเห็นในรายงาน)
      if (_exitQuoteData.fee != null && _exitQuoteData.duration_min != null) {
        try {
          const q = _exitQuoteData;
          const res = await api("/api/cashier/collect", {
            method: "POST",
            body: JSON.stringify({
              license_plate: q.plate,
              vehicle_type: q.vehicle_type,
              member_level: q.member_level,
              entry_time: q.entry?.time || null,
              exit_time: q.exit?.time || null,
              duration_min: q.duration_min,
              fee: q.fee,
              discount: q.discount || 0,
              stamp_code: q.stamp_code || null,
              stamp_name: q.stamp_name || null,
              received: q.received != null ? q.received : null,
              note: "ไม่พิมพ์ใบเสร็จ",
              entry_event_id: q.entry_event_id ?? null,
              exit_event_id: q.exit_event_id ?? null,
            }),
          });
          if (res.ok) { const r = await res.json(); q.slip_no = r.slip_no; }
          else {
            const err = await res.json().catch(() => ({}));
            toast(err.detail || "บันทึกการเก็บเงินไม่สำเร็จ", res.status === 409 ? "warn" : "error");
          }
        } catch (e) { console.warn("collect (no-print) failed:", e); }
      }
    }
    try { await exitOpenGate(); }
    catch (e) { console.warn("gate failed:", e); }
  } finally {
    closeExitModal();          // ปิดเสมอ
  }
}

function closeExitModal() {
  document.getElementById("exit-modal").classList.remove("open");
  _exitQuoteData = null;
  // ถ้ากำลังอยู่หน้าเก็บเงิน → รีเฟรชตารางสรุปกะ (เพิ่งเก็บเงินบิลใหม่)
  const cv = document.getElementById("view-cashier");
  if (cv && cv.classList.contains("active")) renderMyShift();
  modalDone();   // ปลดล็อกคิว → เด้งคันถัดไป
}

// ป้ายชื่อกล้องแบบสั้น สำหรับแสดงใน modal/toast
function _camLabel(key) {
  return {
    car_entry: "🚗 ขาเข้า (รถยนต์)",
    car_exit:  "🚗 ขาออก (รถยนต์)",
    mc_entry:  "🏍️ ขาเข้า (มอ’ไซค์)",
    mc_exit:   "🏍️ ขาออก (มอ’ไซค์)",
  }[key] || key;
}

async function exitOpenGate() {
  if (!_exitEventKey) {
    toast("ไม่ทราบกล้องที่จับได้ — กรุณาเปิดไม้กั้นด้วยตนเอง", "warn");
    return;
  }
  try {
    const res = await api("/api/cameras/barrier", {
      method: "POST",
      body: JSON.stringify({ camera_key: _exitEventKey, operation: "on", barrier_gate_num: 1 }),
    });
    if (!res.ok) throw new Error(await res.text());
    toast(`เปิดไม้กั้น ${_camLabel(_exitEventKey)} สำเร็จ`, "success");
  } catch (e) { toast("ผิดพลาด: " + e.message, "error"); }
}

// ============================================================
// SLIP PRINTING
// ============================================================
let _receiptConfig = {};

async function loadReceiptConfig() {
  try { _receiptConfig = await api("/api/settings/receipt").then(r => r.json()); }
  catch { _receiptConfig = {}; }
}

function shiftLabelShort(s) { return s === "night" ? "กะดึก" : "กะเช้า"; }

function receiptConditions() {
  // คืน array ของบรรทัดเงื่อนไขการจอด (สูงสุด 10 บรรทัด) — ใช้ใน slip + QR code
  const c = _receiptConfig.conditions;
  if (Array.isArray(c)) return c.slice(0, 10);
  if (typeof c === "string") return c.split("\n").map(s => s.trim()).filter(Boolean).slice(0, 10);
  return [];
}

// บัตรจอด: หัวสลิป + ทะเบียน + วันเวลาเข้า + เงื่อนไขการจอด + เจ้าหน้าที่/กะ + ช่องประทับตรา
function renderSlip(q) {
  const rc = _receiptConfig;
  document.getElementById("sp-shop").textContent = rc.shop_name || "ลานจอดรถ";
  document.getElementById("sp-plate").textContent = q.plate || "—";
  const entryIso = (q.entry && q.entry.time) || (q.exit && q.exit.time);
  document.getElementById("sp-entry").textContent = entryIso ? fmtSlipDateTime(entryIso) : "—";
  document.getElementById("sp-conditions").innerHTML =
    receiptConditions().map(line => `<div>• ${line}</div>`).join("");
  const shift = CURRENT_USER?.active_shift;
  document.getElementById("sp-staff").textContent =
    `${CURRENT_USER?.username || ""} (${shiftLabelShort(shift)})`;

  // ใบเสร็จขาออก (มี fee) → ตัดเงื่อนไขการจอด + ช่องว่าง + กล่องประทับตราออก
  // บัตรจอดขาเข้า (ไม่มี fee) → แสดงครบเหมือนเดิม
  const isReceipt = q.fee != null && q.duration_min != null;
  ["sp-cond-block", "sp-gap", "sp-stamp-box"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.style.display = isReceipt ? "none" : "";
  });

  // บรรทัดค่าจอด/ส่วนลด/สุทธิ: แสดงเฉพาะตอนพิมพ์ใบเสร็จ (มี q.fee)
  const feeRow = document.getElementById("sp-fee-row");
  const feeEl = document.getElementById("sp-fee");
  if (feeRow && feeEl) {
    if (q.fee != null && q.duration_min != null) {
      feeRow.style.display = "";

      // เลขสลิป + เวลาออก + เวลาจอดรวม
      const slipEl = document.getElementById("sp-slip-no");
      if (slipEl) slipEl.textContent = q.slip_no || "—";
      const exitEl = document.getElementById("sp-exit");
      if (exitEl && q.exit?.time) exitEl.textContent = fmtSlipDateTime(q.exit.time);
      const durEl = document.getElementById("sp-duration");
      if (durEl) {
        const h = Math.floor(q.duration_min / 60);
        const mn = q.duration_min % 60;
        durEl.textContent = h ? `${h} ชม. ${mn} นาที` : `${mn} นาที`;
      }

      // ค่าจอด
      feeEl.textContent = Number(q.fee).toFixed(0);

      const discount = Number(q.discount || 0);
      const net = Number(q.net ?? (q.fee - discount));
      const recv = Number(q.received || 0);

      // ตราประทับ — แสดงเสมอบนใบเสร็จ (นิติต้องเห็นเหตุผลส่วนลด); ไม่มีก็ระบุ "ไม่มีตราประทับ"
      const stampLine = document.getElementById("sp-stamp-line");
      document.getElementById("sp-stamp-name").textContent =
        (q.stamp_code || q.stamp_name)
          ? (q.stamp_code ? `${q.stamp_code} — ${q.stamp_name || ""}` : q.stamp_name)
          : "ไม่มีตราประทับ";
      stampLine.style.display = "";

      // ส่วนลด
      const discLine = document.getElementById("sp-discount-line");
      if (discount > 0) {
        document.getElementById("sp-discount").textContent = discount.toFixed(0);
        discLine.style.display = "";
      } else { discLine.style.display = "none"; }

      // ยอดสุทธิ (แสดงเสมอ — แม้ไม่มีส่วนลด)
      const netLine = document.getElementById("sp-net-line");
      document.getElementById("sp-net").textContent = net.toFixed(0);
      netLine.style.display = "";

      // เงินรับ / เงินทอน
      const rcvLine = document.getElementById("sp-received-line");
      const chgLine = document.getElementById("sp-change-line");
      if (recv > 0) {
        document.getElementById("sp-received").textContent = recv.toFixed(0);
        document.getElementById("sp-change").textContent = (recv - net).toFixed(0);
        rcvLine.style.display = "";
        chgLine.style.display = "";
      } else {
        rcvLine.style.display = "none";
        chgLine.style.display = "none";
      }
    } else {
      feeRow.style.display = "none";
    }
  }

}

// พิมพ์ #slip-print — twoCopies=true จะพิมพ์ 2 ใบ (ลูกค้า / รปภ.-นิติ)
// พิมพ์เป็น "job เดียว" ต่อ 2 สำเนากันในม้วนเดียว คั่นด้วยเส้นตัด — ไม่ใช้ page-break
// (page-break/2 job ทำให้เครื่องเลื่อนกระดาษยาว = เปลืองมาก) รปภ. ตัด/ฉีกตรงเส้นเอง 1 ครั้ง
async function doPrintSlip(twoCopies) {
  const slip = document.getElementById("slip-print");
  let restore = null;
  if (twoCopies) {
    restore = slip.innerHTML;
    slip.innerHTML =
      `<div>${restore}</div>` +
      `<div class="slip-cutline">✂ - - - - - - ตัดตรงนี้ - - - - - - ✂</div>` +
      `<div>${restore}</div>`;
  }
  slip.style.display = "block";
  // รอ 1 paint frame ให้ DOM render เสร็จก่อนสั่งพิมพ์
  // (สำคัญตอนใช้ --kiosk-printing เพราะมันยิงตรงไป printer ไม่มี dialog ให้ผู้ใช้รอ)
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  window.print();
  slip.style.display = "none";
  if (restore !== null) slip.innerHTML = restore;  // คืน template (มี id) ให้พิมพ์ครั้งถัดไป
}

// พิมพ์ใบเสร็จย้อนหลัง (จากรายการธุรกรรม) — ไม่บันทึกซ้ำ แค่ render + print 2 สำเนา
async function reprintReceipt(t) {
  try {
    await loadReceiptConfig();
    const disc = Number(t.discount || 0);
    const q = {
      plate: t.license_plate,
      vehicle_type: t.vehicle_type,
      member_level: t.member_level,
      slip_no: t.slip_no,
      entry: t.entry_time ? { time: t.entry_time } : null,
      exit: { time: t.exit_time },
      duration_min: t.duration_min || 0,
      fee: Number(t.fee || 0),
      discount: disc,
      net: t.net_fee != null ? Number(t.net_fee) : Number(t.fee || 0) - disc,
      received: t.received != null ? Number(t.received) : 0,
      stamp_code: t.stamp_code,
      stamp_name: t.stamp_name,
    };
    renderSlip(q);
    await doPrintSlip(true);
  } catch (e) { toast("พิมพ์ใบเสร็จไม่สำเร็จ: " + e.message, "error"); }
}

async function printSlip() {
  if (!_exitQuoteData) return;
  try {
    const q = _exitQuoteData;
    // collect transaction เฉพาะกรณีมีค่าจอด (exit flow) — entry ticket ไม่บันทึก
    const isReceipt = q.fee != null && q.duration_min != null;
    if (isReceipt) {
      const res = await api("/api/cashier/collect", {
        method: "POST",
        body: JSON.stringify({
          license_plate: q.plate,
          vehicle_type: q.vehicle_type,
          member_level: q.member_level,
          entry_time: q.entry?.time || null,
          exit_time: q.exit?.time || null,
          duration_min: q.duration_min,
          fee: q.fee,
          discount: q.discount || 0,
          stamp_code: q.stamp_code || null,
          stamp_name: q.stamp_name || null,
          received: q.received != null ? q.received : null,
          entry_event_id: q.entry_event_id ?? null,
          exit_event_id: q.exit_event_id ?? null,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "collect failed");   // 409 = เก็บรอบนี้ไปแล้ว → โชว์เลขสลิปเดิม
      }
      const collected = await res.json();
      q.slip_no = collected.slip_no;
    }
    await loadReceiptConfig();
    renderSlip(q);
    // บัตรจอดขาเข้า (ไม่มีค่าจอด) → พิมพ์ท่อนเดียว
    // ใบเสร็จขาออก (มีค่าจอด) → พิมพ์ 2 ท่อนต่อใบ (คั่นเส้นตัด): 1 ให้ลูกค้า, 1 ให้ รปภ./นิติเก็บไว้
    await doPrintSlip(isReceipt);

    // หมายเหตุ: ไม่ปิด modal / เปิดไม้กั้นที่นี่ — ให้ caller (exitPrintReceipt / printAndOpen) จัดการ
  } catch (e) { toast("พิมพ์ไม่สำเร็จ: " + e.message, "error"); throw e; }
}

// กดเมื่อไม่ต้องการพิมพ์สลิป → เปิดไม้กั้นกล้องที่จับได้และปิด modal
async function skipPrintAndOpen() {
  try {
    try { await exitOpenGate(); }
    catch (e) { console.warn("gate failed:", e); }
  } finally {
    closeUnknownModal();      // ปิดเสมอ
  }
}

// พิมพ์ตั๋ว unknown + เปิดไม้กั้น + ปิด modal
async function printUnknownAndOpen() {
  try {
    // เปิดไม้กั้นก่อน แล้วค่อยพิมพ์ (window.print() บล็อก main thread → กันไม้กั้นถูกหน่วง)
    try { await exitOpenGate(); }
    catch (e) { console.warn("gate failed:", e); }
    try { await printSlip(); }
    catch (e) { console.warn("print failed:", e); }
  } finally {
    closeUnknownModal();      // ปิดเสมอ
  }
}

// ทดสอบปริ้น (ใช้ข้อมูลตัวอย่าง — ไม่บันทึก transaction)
async function testPrintSlip() {
  await loadReceiptConfig();
  renderSlip({
    plate: "กข 1234",
    entry: { time: new Date().toISOString() },
    exit: { time: new Date().toISOString() },
  });
  const slip = document.getElementById("slip-print");
  slip.style.display = "block";
  window.print();
  slip.style.display = "none";
}

// ============================================================
// CASHIER VIEW
// ============================================================
async function initCashierView() {
  await loadReceiptConfig();
  // โหลดรายการรถในลาน
  try {
    const rows = await api("/api/parking/inside").then(r => r.json());
    const sel = document.getElementById("cs-select");
    sel.innerHTML = '<option value="">— เลือกรถที่จอดอยู่ —</option>' +
      rows.map(r => `<option value="${r.license_plate}">${r.license_plate} (${r.camera_name})</option>`).join("");
  } catch { /* ignore */ }
  renderMyShift();
}

// ระยะเวลาจอด (นาที) -> "X ชม. Y นาที"
function fmtDuration(min) {
  min = Math.max(0, parseInt(min) || 0);
  const h = Math.floor(min / 60), mn = min % 60;
  return h ? `${h} ชม. ${mn} นาที` : `${mn} นาที`;
}

// ----- หน้าเก็บเงิน: ตารางบิลในกะนี้ (ยังไม่ส่งยอด) -----
async function renderMyShift() {
  const totalEl = document.getElementById("myshift-total");
  if (!totalEl) return;
  try {
    // สรุปปิดกะเอาเฉพาะยอดรวม (ไม่แจกแจงรายการ)
    const d = await api("/api/cashier/my-shift").then(r => r.json());
    document.getElementById("myshift-count").textContent = (d.count || 0).toLocaleString();
    totalEl.textContent = (d.total_net || 0).toLocaleString();
  } catch (e) { /* เงียบ — ไม่รบกวนการทำงาน */ }
}

async function submitShift() {
  const total = document.getElementById("myshift-total").textContent;
  const count = document.getElementById("myshift-count").textContent;
  if (!parseInt(count)) { toast("ยังไม่มีรายการให้ส่งยอด", "warn"); return; }
  if (!confirm(`ยืนยันส่งยอด ${count} รายการ รวม ${total} บาท ?\nหลังส่งแล้วรายการจะถูกย้ายไปให้แอดมินตรวจ`)) return;
  try {
    const res = await api("/api/cashier/submit-shift", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
    toast(`ส่งยอดสำเร็จ — ${data.count} รายการ รวม ${(data.total_net || 0).toLocaleString()} บาท ✅`, "success");
    renderMyShift();
  } catch (e) { toast("ส่งยอดไม่สำเร็จ: " + e.message, "error"); }
}

// ----- หน้า "ปิดกะ / ส่งยอด" (staff) — สรุปยอดค้างส่ง + ปุ่มส่ง + ประวัติที่เคยส่งของตัวเอง -----
async function loadMyShiftPage() {
  await renderMyShiftPageSummary();
  await loadMyShiftHistory();
}

async function renderMyShiftPageSummary() {
  const countEl = document.getElementById("ms-count");
  if (!countEl) return;
  try {
    const d = await api("/api/cashier/my-shift").then(r => r.json());
    countEl.textContent = (d.count || 0).toLocaleString();
    document.getElementById("ms-total").textContent = (d.total_net || 0).toLocaleString();
  } catch (e) { /* เงียบ — ไม่รบกวนการทำงาน */ }
}

async function submitMyShift() {
  const count = document.getElementById("ms-count").textContent;
  const total = document.getElementById("ms-total").textContent;
  if (!parseInt(count)) { toast("ยังไม่มีรายการให้ส่งยอด", "warn"); return; }
  if (!confirm(`ยืนยันส่งยอด ${count} รายการ รวม ${total} บาท ?\nหลังส่งแล้วรายการจะถูกย้ายไปให้แอดมินตรวจ`)) return;
  try {
    const res = await api("/api/cashier/submit-shift", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
    toast(`ส่งยอดสำเร็จ — ${data.count} รายการ รวม ${(data.total_net || 0).toLocaleString()} บาท ✅`, "success");
    renderMyShiftPageSummary();
    loadMyShiftHistory();
    renderMyShift();   // sync widget เล็กในหน้าเก็บเงินด้วย ถ้ามี
  } catch (e) { toast("ส่งยอดไม่สำเร็จ: " + e.message, "error"); }
}

// ประวัติที่เคยส่งยอด — reuse endpoint เดียวกับหน้า admin "สรุปยอดรายการ" (backend กรองให้
// พนักงานเห็นแค่ของตัวเองอัตโนมัติ) และ reuse openShiftDetail() เดียวกันสำหรับดูรายละเอียด
async function loadMyShiftHistory() {
  const body = document.getElementById("my-shift-history-body");
  if (!body) return;
  body.innerHTML = `<tr><td colspan="5" class="muted" style="text-align:center">⏳ กำลังโหลด...</td></tr>`;
  try {
    const d = await api("/api/cashier/shift-submissions").then(r => r.json());
    const items = d.items || [];
    body.innerHTML = items.length
      ? items.map(it => {
          const from = it.period_start ? fmtDateTimeDMY(it.period_start) : "—";
          const to = it.period_end ? fmtDateTimeDMY(it.period_end) : fmtDateTimeDMY(it.created_at);
          return `<tr>
          <td>${SHIFT_LABEL[it.shift] || it.shift}</td>
          <td><span class="muted" style="font-size:12px">${from}<br>ถึง ${to}</span></td>
          <td>${it.count}</td>
          <td><b style="color:var(--gold)">${(it.total_net || 0).toLocaleString()}</b></td>
          <td><button class="btn btn-secondary btn-sm" onclick="openShiftDetail(${it.id})">📋 ดูรายการ</button></td>
        </tr>`; }).join("")
      : `<tr><td colspan="5" class="muted" style="text-align:center">ยังไม่เคยส่งยอด</td></tr>`;
  } catch (e) {
    body.innerHTML = `<tr><td colspan="5" class="muted" style="text-align:center">โหลดข้อมูลไม่สำเร็จ</td></tr>`;
  }
}

// ----- ใบเสร็จย้อนหลัง (หน้าเก็บเงิน): ค้น + พิมพ์ซ้ำ -----
let _receiptLookupList = [];

async function lookupReceipts() {
  const plate = document.getElementById("rc-lookup-plate").value.trim();
  const slip = document.getElementById("rc-lookup-slip").value.trim();
  const body = document.getElementById("receipts-body");
  if (!plate && !slip) { toast("กรอกทะเบียนหรือเลขที่ใบเสร็จก่อน", "warn"); return; }
  const params = new URLSearchParams();
  if (plate) params.set("plate", plate);
  if (slip) params.set("slip", slip);
  body.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center">⏳ กำลังค้นหา...</td></tr>`;
  try {
    _receiptLookupList = await api(`/api/cashier/receipts?${params}`).then(r => r.json());
    if (!_receiptLookupList.length) {
      body.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center">ไม่พบใบเสร็จ</td></tr>`;
      return;
    }
    body.innerHTML = _receiptLookupList.map((t, i) => {
      const net = t.net_fee != null ? t.net_fee : (t.fee || 0) - (t.discount || 0);
      return `<tr>
        <td><b>${t.slip_no}</b></td>
        <td><span class="muted" style="font-family:monospace;font-size:12px">${fmtDateTimeDMY(t.created_at)}</span></td>
        <td>${t.license_plate}</td>
        <td>${fmtDuration(t.duration_min)}</td>
        <td><b style="color:var(--gold)">${Math.round(net).toLocaleString()}</b></td>
        <td><button class="btn btn-secondary btn-sm" onclick="reprintReceipt(_receiptLookupList[${i}])">🖨️ พิมพ์</button></td>
      </tr>`;
    }).join("");
  } catch (e) {
    body.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center">ค้นหาไม่สำเร็จ</td></tr>`;
  }
}

// ----- หน้า admin: สรุปยอดรายการ (ลิสต์การส่งยอด) -----
// (ใช้ SHIFT_LABEL ที่ประกาศไว้แล้วด้านล่าง — กะเช้า/กะดึก)

async function loadShiftSummary() {
  const body = document.getElementById("shift-summary-body");
  if (!body) return;
  const start = document.getElementById("ss-start").value;
  const end = document.getElementById("ss-end").value;
  const qs = [];
  if (start) qs.push("start=" + start + "T00:00:00");
  if (end) qs.push("end=" + end + "T23:59:59");
  body.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center">⏳ กำลังโหลด...</td></tr>`;
  try {
    const d = await api("/api/cashier/shift-submissions" + (qs.length ? "?" + qs.join("&") : "")).then(r => r.json());
    const items = d.items || [];
    body.innerHTML = items.length
      ? items.map(it => {
          const from = it.period_start ? fmtDateTimeDMY(it.period_start) : "—";
          const to = it.period_end ? fmtDateTimeDMY(it.period_end) : fmtDateTimeDMY(it.created_at);
          return `<tr>
          <td>${it.submitted_name || it.submitted_by || "—"}</td>
          <td>${SHIFT_LABEL[it.shift] || it.shift}</td>
          <td><span class="muted" style="font-size:12px">${from}<br>ถึง ${to}</span></td>
          <td>${it.count}</td>
          <td><b style="color:var(--gold)">${(it.total_net || 0).toLocaleString()}</b></td>
          <td><button class="btn btn-secondary btn-sm" onclick="openShiftDetail(${it.id})">📋 ดูรายการ</button></td>
        </tr>`; }).join("")
      : `<tr><td colspan="6" class="muted" style="text-align:center">ยังไม่มียอดที่ส่งเข้ามา</td></tr>`;
    document.getElementById("ss-grand-count").textContent = (d.grand_count || 0).toLocaleString();
    document.getElementById("ss-grand-net").textContent = (d.grand_net || 0).toLocaleString();
  } catch (e) {
    body.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center">โหลดข้อมูลไม่สำเร็จ</td></tr>`;
  }
}

let _shiftDetailData = null;

async function openShiftDetail(id) {
  try {
    const d = await api("/api/cashier/shift-submissions/" + id).then(r => r.json());
    _shiftDetailData = d;
    const rows = d.rows || [];
    document.getElementById("sd-title").textContent =
      `ยอดที่ส่ง · ${SHIFT_LABEL[d.shift] || d.shift} · ${d.submitted_name || d.submitted_by || "—"}`;
    document.getElementById("sd-meta").textContent =
      `ส่งเมื่อ ${fmtDateTimeDMY(d.created_at)} · ${d.count} รายการ · ยอดสุทธิ ${(d.total_net || 0).toLocaleString()} บาท`;
    document.getElementById("shift-detail-body").innerHTML = rows.length
      ? rows.map(r => `<tr>
          <td>${r.license_plate || "—"}</td>
          <td>${memberLevelLabel(r.member_level)}</td>
          <td>${vehicleTypeLabel(r.vehicle_type)}</td>
          <td>${fmtDateTimeDMY(r.entry_time)}</td>
          <td>${fmtDateTimeDMY(r.exit_time)}</td>
          <td>${fmtDuration(r.duration_min)}</td>
          <td>${(r.net_fee || 0).toLocaleString()}</td>
        </tr>`).join("")
      : `<tr><td colspan="7" class="muted" style="text-align:center">ไม่มีรายการ</td></tr>`;
    document.getElementById("sd-count").textContent = d.count || 0;
    document.getElementById("sd-total").textContent = (d.total_net || 0).toLocaleString();
    document.getElementById("shift-detail-modal").classList.add("open");
  } catch (e) { toast("เปิดรายละเอียดไม่สำเร็จ: " + e.message, "error"); }
}

// พิมพ์สรุปยอดปิดกะ — เฉพาะยอดรวม (ไม่พิมพ์รายการย่อยทีละคัน ตามที่ลูกค้าขอ)
function printShiftSummary() {
  const d = _shiftDetailData;
  if (!d) { toast("ยังไม่มีข้อมูล — เปิดดูรายการก่อน", "error"); return; }
  const title = `สรุปยอดที่ส่ง · ${SHIFT_LABEL[d.shift] || d.shift}`;
  const w = window.open("", "_blank", "width=480,height=420");
  w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${title}</title>
    <style>
      body{font-family:'Segoe UI',Tahoma,sans-serif;padding:24px;color:#000}
      h2{margin:0 0 12px}
      .meta{color:#555;font-size:13px;margin-bottom:4px}
      table{width:100%;border-collapse:collapse;font-size:15px;margin-top:16px}
      td{padding:8px 4px;border-bottom:1px solid #ccc}
      td:last-child{text-align:right;font-weight:700}
      .grand td{font-size:20px;border-top:2px solid #000;border-bottom:none;padding-top:14px}
      @media print{body{padding:8mm}}
    </style></head><body>
      <h2>${title}</h2>
      <div class="meta">ผู้ส่งยอด: ${d.submitted_name || d.submitted_by || "—"}</div>
      <div class="meta">ส่งเมื่อ: ${fmtDateTimeDMY(d.created_at)}</div>
      <table>
        <tr><td>จำนวนรายการ</td><td>${d.count || 0} รายการ</td></tr>
        <tr class="grand"><td>ยอดสุทธิรวม</td><td>${(d.total_net || 0).toLocaleString()} บาท</td></tr>
      </table>
      <script>window.onload=()=>setTimeout(()=>window.print(),300)<\/script>
    </body></html>`);
  w.document.close();
}

async function cashierQuote() {
  const plate = document.getElementById("cs-plate").value.trim().toUpperCase();
  if (!plate) { toast("กรุณากรอกป้ายทะเบียน", "error"); return; }
  const result = document.getElementById("cashier-result");
  result.style.display = "block";
  result.innerHTML = `<div class="cashier-loading">⏳ กำลังคำนวณ...</div>`;
  try {
    const q = await api(`/api/cashier/quote?plate=${encodeURIComponent(plate)}`).then(r => r.json());
    _exitQuoteData = q;
    _exitEventKey = null; // manual cashier — ไม่รู้กล้อง
    const h = Math.floor(q.duration_min / 60), mn = q.duration_min % 60;
    const durStr = h ? `${h} ชม. ${mn} นาที` : `${mn} นาที`;
    const noCollect = q.already_settled || q.member_free;
    const noCollectMsg = q.already_settled
      ? `✅ รอบนี้เก็บเงินแล้ว (สลิป ${q.settled_slip_no}) — ไม่ต้องเก็บซ้ำ`
      : (q.member_free ? "✅ สมาชิก — ไม่ต้องเก็บเงิน" : "");
    const snapHtml = q.exit?.snapshot_path
      ? `<img src="${q.exit.snapshot_path}" class="cashier-snap" onclick="showImg('${q.exit.snapshot_path}')" />`
      : "";
    result.innerHTML = `
      <div class="cashier-card settings-card">
        ${snapHtml}
        <div class="cashier-info">
          <div class="cashier-plate">${q.plate}</div>
          <div>${memberLevelLabel(q.member_level)} · ${vehicleTypeLabel(q.vehicle_type)}</div>
          <div class="cashier-rows">
            <span>เวลาเข้า</span><span>${q.entry ? fmtDateTimeTH(q.entry.time) : '<span style="color:var(--warn)">ไม่พบ</span>'}</span>
            <span>เวลาออก (ปัจจุบัน)</span><span>${fmtDateTimeTH(q.exit.time)}</span>
            <span>ระยะเวลาจอด</span><span>${durStr}</span>
            <span>ฟรี</span><span>${q.free_minutes} นาที</span>
          </div>
          <div class="cashier-breakdown">
            ${(q.breakdown || []).map(b => `<div>• ${b}</div>`).join("")}
          </div>
          <div class="cashier-fee ${q.fee === 0 ? 'free' : ''}">${q.fee === 0 ? "ฟรี 🎉" : q.fee.toFixed(0) + " บาท"}</div>
          <div style="display:flex;gap:10px;margin-top:16px;flex-wrap:wrap">
            ${noCollect
              ? `<div class="overdue-warning" style="margin:0">${noCollectMsg}</div>`
              : `<button class="btn btn-primary" onclick="printSlip()">🖨️ เก็บเงิน & พิมพ์สลิป</button>`}
            ${_exitEventKey ? `<button class="btn btn-success" onclick="exitOpenGate()">↑ เปิดไม้กั้น</button>` : ""}
            <button class="btn btn-secondary" onclick="document.getElementById('cashier-result').style.display='none'">ล้าง</button>
          </div>
        </div>
      </div>`;
  } catch (e) {
    result.innerHTML = `<div class="cashier-loading" style="color:var(--danger)">❌ ${e.message}</div>`;
  }
}

// ============================================================
// PRICING EDITOR (admin)
// ============================================================
let _pricingConfig = {};
const VEHICLE_LABELS = { car: "🚗 รถยนต์", motorcycle: "🏍️ มอเตอร์ไซค์" };
const MEMBER_LABELS  = { vip: "🌟 VIP", member: "👤 Member", visitor: "🚶 Visitor" };

async function loadPricingEditor() {
  try {
    _pricingConfig = await api("/api/settings/pricing").then(r => r.json());
  } catch { _pricingConfig = {}; }
  renderPricingEditor();
}

// แต่ละ ระดับสมาชิก fix mode ตาม business rule:  VIP → free, Member → monthly, Visitor → hourly
const LEVEL_MODE = { vip: "free", member: "monthly", visitor: "hourly" };
const MODE_LABEL = {
  free:    '<span class="badge badge-mode-free">🆓 ฟรีตลอด</span>',
  monthly: '<span class="badge badge-mode-monthly">📅 รายเดือน</span>',
  hourly:  '<span class="badge badge-mode-hourly">🕐 รายชั่วโมง</span>',
};

function _defaultRule(ml) {
  if (ml === "vip") return { mode: "free" };
  if (ml === "member") return { mode: "monthly", monthly_fee: 1000 };
  return { mode: "hourly", free_minutes: 10, hourly_rate: 20, daily_cap: 200 };
}

function _ruleDescription(rule) {
  const m = rule.mode;
  if (m === "free") return "ไม่เรียกเก็บเงิน — ฟรีค่าจอดทั้งหมด";
  if (m === "monthly") return `ชำระรายเดือน ${rule.monthly_fee?.toLocaleString() ?? 0} บาท/เดือน (ตู้ไม่เก็บเงิน)`;
  const cap = rule.daily_cap > 0 ? ` · เพดาน ${rule.daily_cap} บ./วัน` : " · ไม่มีเพดาน";
  return `ฟรี ${rule.free_minutes || 0} นาที + ${rule.hourly_rate || 0} บ./ชม.${cap}`;
}

function _ruleName(vt, ml, rule) {
  if (rule._name) return rule._name;
  const vL = vt === "car" ? "รถยนต์" : "มอเตอร์ไซค์";
  const mL = ml === "vip" ? "VIP" : ml === "member" ? "Member" : "Visitor";
  return `${vL} - ${mL}`;
}

// ---- list view ----
let _prSelected = null;  // { vt, ml }

function renderPricingEditor() {
  const tbody = document.getElementById("pricing-body");
  if (!tbody) return;
  let html = "";
  for (const vt of ["car", "motorcycle"]) {
    for (const ml of ["vip", "member", "visitor"]) {
      const rule = (_pricingConfig[vt] || {})[ml] || _defaultRule(ml);
      const selected = _prSelected && _prSelected.vt === vt && _prSelected.ml === ml;
      html += `<tr class="pricing-row${selected ? ' selected' : ''}" onclick="selectPricingRow('${vt}','${ml}')" ondblclick="openPricingModal('${vt}','${ml}')">
        <td><input type="radio" name="pr-sel" ${selected ? 'checked' : ''} onclick="event.stopPropagation();selectPricingRow('${vt}','${ml}')" /></td>
        <td><b>${_ruleName(vt, ml, rule)}</b></td>
        <td>${VEHICLE_LABELS[vt]}</td>
        <td>${MEMBER_LABELS[ml]}</td>
        <td>${MODE_LABEL[rule.mode] || rule.mode}</td>
        <td><span class="muted">${_ruleDescription(rule)}</span></td>
      </tr>`;
    }
  }
  tbody.innerHTML = html;
  document.getElementById("pr-tb-edit").disabled = !_prSelected;
  document.getElementById("pr-tb-reset").disabled = !_prSelected;
}

function selectPricingRow(vt, ml) {
  _prSelected = { vt, ml };
  renderPricingEditor();
}

function editSelectedPricing() {
  if (!_prSelected) { toast("เลือกกฎจากตารางก่อน", "warn"); return; }
  openPricingModal(_prSelected.vt, _prSelected.ml);
}

function resetSelectedPricing() {
  if (!_prSelected) return;
  const { vt, ml } = _prSelected;
  if (!confirm(`คืนค่ากฎเริ่มต้นของ ${VEHICLE_LABELS[vt]} / ${MEMBER_LABELS[ml]}?`)) return;
  _pricingConfig[vt] = _pricingConfig[vt] || {};
  _pricingConfig[vt][ml] = _defaultRule(ml);
  persistPricingConfig().then(() => {
    renderPricingEditor();
    toast("คืนค่าเริ่มต้นแล้ว", "success");
  });
}

// ---- modal ----
let _prEditing = null;  // { vt, ml, mode }

function openPricingModal(vt, ml) {
  _prEditing = { vt, ml, mode: null };
  const rule = (_pricingConfig[vt] || {})[ml] || _defaultRule(ml);
  document.getElementById("pr-modal-title").textContent =
    `แก้ไข กฎคิดเงิน — ${VEHICLE_LABELS[vt]} / ${MEMBER_LABELS[ml]}`;
  document.getElementById("prm-name").value = rule._name || _ruleName(vt, ml, rule);
  document.getElementById("prm-vt-label").value = VEHICLE_LABELS[vt];
  document.getElementById("prm-ml-label").value = MEMBER_LABELS[ml];
  document.getElementById("prm-monthly").value = rule.monthly_fee ?? 1000;
  document.getElementById("prm-free").value = rule.free_minutes ?? 10;
  document.getElementById("prm-rate").value = rule.hourly_rate ?? 20;
  document.getElementById("prm-cap").value = rule.daily_cap ?? 200;
  document.getElementById("prm-test-min").value = 180;
  prSetMode(rule.mode || LEVEL_MODE[ml]);
  document.getElementById("pricing-modal").classList.add("open");
}

function closePricingModal() {
  document.getElementById("pricing-modal").classList.remove("open");
  _prEditing = null;
}

function prSetMode(mode) {
  if (!_prEditing) return;
  _prEditing.mode = mode;
  document.querySelectorAll(".pr-mode-tab").forEach(b => {
    b.classList.toggle("active", b.dataset.mode === mode);
  });
  document.querySelectorAll(".pr-mode-body").forEach(b => b.style.display = "none");
  document.getElementById(`pr-body-${mode}`).style.display = "block";
  if (mode === "hourly") testPricingCalc();
}

function testPricingCalc() {
  const min = parseInt(document.getElementById("prm-test-min").value) || 0;
  const free = parseInt(document.getElementById("prm-free").value) || 0;
  const rate = parseFloat(document.getElementById("prm-rate").value) || 0;
  const cap = parseFloat(document.getElementById("prm-cap").value) || 0;
  const billable = Math.max(0, min - free);
  const hours = Math.ceil(billable / 60);
  let fee = hours * rate;
  let note = `${hours} ชม. × ${rate} = ${fee}`;
  if (cap > 0) {
    const days = Math.max(1, Math.ceil(min / 1440));
    const maxTotal = days * cap;
    if (fee >= maxTotal) {
      fee = maxTotal;
      note = `เพดาน ${days} วัน × ${cap} = ${fee} บาท`;
    } else {
      note += ` (เพดาน ${days}×${cap}=${maxTotal})`;
    }
  }
  document.getElementById("prm-test-result").textContent = `${fee} บาท · ${note}`;
}

async function savePricingModal() {
  if (!_prEditing) return;
  const { vt, ml, mode } = _prEditing;
  const name = document.getElementById("prm-name").value.trim();
  if (!name) { toast("กรุณากรอกชื่อกฎ", "warn"); return; }

  let rule;
  if (mode === "free") {
    rule = { mode: "free", _name: name };
  } else if (mode === "monthly") {
    const monthly = parseFloat(document.getElementById("prm-monthly").value) || 0;
    if (monthly <= 0) { toast("กรุณากรอกค่าจอดรายเดือน", "warn"); return; }
    rule = { mode: "monthly", monthly_fee: monthly, _name: name };
  } else {
    const free_minutes = parseInt(document.getElementById("prm-free").value) || 0;
    const hourly_rate = parseFloat(document.getElementById("prm-rate").value) || 0;
    const daily_cap = parseFloat(document.getElementById("prm-cap").value) || 0;
    if (hourly_rate <= 0) { toast("กรุณากรอกราคาต่อชั่วโมง", "warn"); return; }
    rule = { mode: "hourly", free_minutes, hourly_rate, daily_cap, _name: name };
  }

  _pricingConfig[vt] = _pricingConfig[vt] || {};
  _pricingConfig[vt][ml] = rule;
  try {
    await persistPricingConfig();
    toast("บันทึกกฎคิดเงินสำเร็จ ✅", "success");
    closePricingModal();
    renderPricingEditor();
  } catch (e) { toast(e.message, "error"); }
}

async function persistPricingConfig() {
  const res = await api("/api/settings/pricing", {
    method: "PUT",
    body: JSON.stringify(_pricingConfig),
  });
  if (!res.ok) {
    const d = await res.json().catch(() => ({}));
    throw new Error(d.detail || "บันทึกไม่สำเร็จ");
  }
}

// เก็บ compat — ถ้ามีโค้ดเก่าเรียก savePricing() ตรงๆ
async function savePricing() { return persistPricingConfig(); }

// ============================================================
// DISCOUNT RULES (admin) — % ส่วนลดตราประทับ ต่อ ประเภทรถ × ระดับสมาชิก
// ============================================================
let _discountConfig = {};

async function loadDiscountEditor() {
  try { _discountConfig = await api("/api/settings/discount").then(r => r.json()); }
  catch { _discountConfig = {}; }
  renderDiscountEditor();
}

function renderDiscountEditor() {
  const el = document.getElementById("discount-editor");
  if (!el) return;
  let html = "";
  for (const vt of ["car", "motorcycle"]) {
    html += `<div class="pricing-vehicle-block settings-card" style="margin-bottom:20px">
      <h3 style="font-size:16px;margin-bottom:14px;color:var(--gold)">${VEHICLE_LABELS[vt]}</h3>
      <div class="pricing-member-grid">`;
    for (const ml of ["vip", "member", "visitor"]) {
      const pct = (_discountConfig[vt] || {})[ml];
      const val = (pct == null ? 0 : pct);
      html += `
        <div class="pricing-rule-card">
          <div class="pricing-rule-title">${MEMBER_LABELS[ml]}</div>
          <div class="pricing-free-row">
            <label>ส่วนลด</label>
            <input type="number" min="0" max="100" step="1" class="pricing-input"
                   id="dc-${vt}-${ml}" value="${val}"
                   oninput="updateDiscountPreview('${vt}','${ml}')" />
            <span>%</span>
          </div>
          <div class="muted" style="font-size:12px;margin-top:6px">
            ตัวอย่าง: ค่าจอด 80 บาท → ลดเหลือ
            <b id="dc-preview-${vt}-${ml}" style="color:var(--success-2)">${(80 * (1 - val/100)).toFixed(0)}</b> บาท
          </div>
        </div>`;
    }
    html += `</div></div>`;
  }
  el.innerHTML = html;
}

function updateDiscountPreview(vt, ml) {
  const v = parseFloat(document.getElementById(`dc-${vt}-${ml}`)?.value) || 0;
  const clamped = Math.max(0, Math.min(100, v));
  const el = document.getElementById(`dc-preview-${vt}-${ml}`);
  if (el) el.textContent = (80 * (1 - clamped / 100)).toFixed(0);
}

async function saveDiscount() {
  const config = {};
  for (const vt of ["car", "motorcycle"]) {
    config[vt] = {};
    for (const ml of ["vip", "member", "visitor"]) {
      const v = parseFloat(document.getElementById(`dc-${vt}-${ml}`)?.value) || 0;
      config[vt][ml] = Math.max(0, Math.min(100, v));
    }
  }
  try {
    const res = await api("/api/settings/discount", { method: "PUT", body: JSON.stringify(config) });
    if (!res.ok) throw new Error("บันทึกไม่สำเร็จ");
    _discountConfig = config;
    toast("บันทึกส่วนลดตราประทับสำเร็จ ✅", "success");
  } catch (e) { toast(e.message, "error"); }
}

// ============================================================
// RECEIPT FORM (admin)
// ============================================================
async function loadReceiptForm() {
  await loadReceiptConfig();
  const rc = _receiptConfig;
  const shopEl = document.getElementById("rc-shop");
  const condEl = document.getElementById("rc-conditions");
  if (shopEl) shopEl.value = rc.shop_name || "";
  if (condEl) {
    const lines = Array.isArray(rc.conditions)
      ? rc.conditions
      : (typeof rc.conditions === "string" ? rc.conditions.split("\n") : []);
    condEl.value = lines.join("\n");
  }
  updateReceiptPreview();
  ["rc-shop", "rc-conditions"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("input", updateReceiptPreview);
  });
}

// อ่านเงื่อนไขจาก textarea: ตัดเหลือ 10 บรรทัด บรรทัดละ ≤40 ตัวอักษร
function readConditionLines() {
  return (document.getElementById("rc-conditions")?.value || "")
    .split("\n").map(s => s.trim().slice(0, 60)).filter(Boolean).slice(0, 10);
}

function updateReceiptPreview() {
  const shop = document.getElementById("rc-shop")?.value || "ลานจอดรถ";
  const lines = readConditionLines();
  const prevShop = document.getElementById("prev-shop");
  const prevCond = document.getElementById("prev-conditions");
  if (prevShop) prevShop.textContent = shop;
  if (prevCond) prevCond.innerHTML = lines.map(l => `<div>• ${l}</div>`).join("");
  const cnt = document.getElementById("rc-line-count");
  if (cnt) cnt.textContent = `${lines.length}/10`;
}

async function saveReceipt() {
  const payload = {
    shop_name: document.getElementById("rc-shop")?.value || "ลานจอดรถ",
    conditions: readConditionLines(),
  };
  try {
    const res = await api("/api/settings/receipt", { method: "PUT", body: JSON.stringify(payload) });
    if (!res.ok) throw new Error("บันทึกไม่สำเร็จ");
    _receiptConfig = payload;
    toast("บันทึกตั้งค่าสลิปสำเร็จ ✅", "success");
  } catch (e) { toast(e.message, "error"); }
}

// ============================================================
// UNKNOWN PLATE MODAL (req 2)
// ============================================================
async function showUnknownModal(ev) {
  try {
    // โชว์ภาพ panorama ความละเอียดสูงก่อน (อ่านป้ายได้ชัด ไม่แตก) —
    // รูป closeup ที่กล้อง crop มาความละเอียดต่ำ ยืดเต็มกรอบแล้วแตก จึงใช้เป็น fallback
    const img = document.getElementById("uk-img");
    const src = ev.snapshot_path || ev.plate_image_path || "";
    if (src) { img.src = src; img.style.display = "block"; }
    else { img.style.display = "none"; }

    document.getElementById("uk-plate").textContent = ev.license_plate || "ไม่ทราบ";
    document.getElementById("uk-datetime").textContent = fmtDateTimeTH(ev.event_time);

    // เตรียมข้อมูลสำหรับพิมพ์สลิป (entry ticket) — ไม่คำนวณค่าจอด
    _exitEventKey = ev.camera_key;

    // แสดงกล้องที่จับได้ใน header
    const ukCam = document.getElementById("uk-cam-info");
    if (ukCam) {
      const label = _camLabel(ev.camera_key) + (ev.camera_name ? ` (${ev.camera_name})` : "");
      ukCam.textContent = `📷 ${label}`;
      ukCam.title = `ไม้กั้นที่จะเปิด: ${ev.camera_key}`;
    }
    _exitQuoteData = {
      plate: ev.license_plate || "ไม่ทราบ",
      entry: { time: ev.event_time },
      exit: { time: ev.event_time },
    };

    document.getElementById("exit-modal").classList.remove("open");  // กันเปิดทับ
    document.getElementById("unknown-modal").classList.add("open");
  } catch (e) {
    console.error("unknown modal:", e);
    _modalFailed(ev);   // ไม่ทิ้งคัน → ใส่กลับคิวลองใหม่
  }
}

function closeUnknownModal() {
  document.getElementById("unknown-modal").classList.remove("open");
  _exitQuoteData = null;
  modalDone();   // ปลดล็อกคิว → เด้งคันถัดไป
}

// ============================================================
// REPORTS — ยอดจอด/ค่าจอดแยกตามกะ (admin, req 5/6)
// ============================================================
const SHIFT_LABEL = { day: "🌞 กะเช้า", night: "🌙 กะดึก" };

// ---------- Snap ล่าสุด (admin — ภาพทะเบียน + ประวัติเข้า-ออกล่าสุด) ----------
async function loadLatestSnaps() {
  const grid = document.getElementById("latest-snap-gallery");
  if (!grid) return;
  try {
    const events = await api("/api/events?limit=12").then(r => r.json());
    if (!events.length) {
      grid.innerHTML = `<div class="muted" style="grid-column:1/-1;text-align:center;padding:20px">ยังไม่มีเหตุการณ์</div>`;
      return;
    }
    grid.innerHTML = events.map(ev => {
      const dir = ev.direction || (ev.camera_key && ev.camera_key.includes("exit") ? "out" : "in");
      const isIn = dir === "in" || dir === "forward";
      const cls = ev.list_status === "blocked" ? "block" : (isIn ? "in" : "out");
      const arrow = isIn ? "เข้า" : "ออก";
      const src = ev.snapshot_path || ev.plate_image_path;
      const thumb = src
        ? `<img class="thumb" src="${src}" onclick="showImg('${src}')" />`
        : `<div class="thumb-empty">${SVG_CAMERA}</div>`;
      const vIcon = ev.vehicle_type === "motorcycle" ? "🏍️" : "🚗";
      const t = new Date(ev.event_time).toLocaleTimeString("th-TH", { hour12: false });
      const d = new Date(ev.event_time).toLocaleDateString("th-TH", { day: "2-digit", month: "2-digit" });
      return `
      <div class="snap-card ${cls}">
        ${thumb}
        <div class="snap-body">
          <div class="snap-plate">${vIcon} ${ev.license_plate || "—"}</div>
          <div class="snap-meta">
            <span>${arrow} · ${d} ${t}</span>
            ${badgeForStatus(ev.list_status)}
          </div>
        </div>
      </div>`;
    }).join("");
  } catch (e) {
    grid.innerHTML = `<div class="muted" style="grid-column:1/-1;text-align:center;padding:20px">โหลดไม่สำเร็จ</div>`;
  }
}

async function loadReports() {
  const params = new URLSearchParams();
  const start = document.getElementById("rp-start")?.value;
  const end = document.getElementById("rp-end")?.value;
  if (start) params.set("start", start + "T00:00:00");
  if (end) params.set("end", end + "T23:59:59");
  try {
    const data = await api(`/api/cashier/shift-report?${params}`).then(r => r.json());
    document.getElementById("rp-grand-count").textContent = data.grand_count || 0;
    document.getElementById("rp-grand-fee").textContent = (data.grand_fee || 0).toFixed(0);
    const tbody = document.getElementById("reports-body");
    tbody.innerHTML = (data.items || []).map(it => `
      <tr>
        <td>${fmtDateDMY(it.date)}</td>
        <td>${SHIFT_LABEL[it.shift] || it.shift}</td>
        <td>${it.count}</td>
        <td><b>${it.total_fee.toFixed(0)}</b></td>
      </tr>`).join("") ||
      `<tr><td colspan="4" style="text-align:center;padding:30px;color:var(--text-dim)">ยังไม่มีข้อมูลในช่วงนี้</td></tr>`;
  } catch (e) { toast("โหลดรายงานไม่สำเร็จ", "error"); }
}

// ============================================================
// MEMBER (สมาชิก/ผู้พักอาศัย) — admin CRUD + photo
// ============================================================
let editingMemberId = null;
let _memberPlates = [];          // local state ของ plates ใน modal
let _membersData = [];           // ข้อมูลที่โหลดมา (ใช้ sort/filter ฝั่ง client)
let _memberSort = { key: "code", dir: "asc" };  // คอลัมน์ที่กำลัง sort

// ค่าใช้เทียบเวลา sort แต่ละคอลัมน์ (string → เทียบตัวอักษรไทย, number → เทียบตัวเลข)
const _memberSortVal = {
  code:        m => m.code || "",
  full_name:   m => m.full_name || "",
  room:        m => m.room || "",
  id_card:     m => m.id_card || "",
  phone:       m => m.phone || "",
  member_type: m => ({ vip: 0, member: 1, visitor: 2 }[m.member_type] ?? 9),
  plate:       m => (m.plates && m.plates[0]?.license_plate) || "",
  list_type:   m => m.list_type || "",
  valid_to:    m => (m.valid_to ? new Date(m.valid_to).getTime() : Infinity),
};

async function loadMembers() {
  const params = new URLSearchParams();
  const v = id => document.getElementById(id)?.value;
  if (v("member-search")) params.set("search", v("member-search"));
  if (v("member-filter-type")) params.set("member_type", v("member-filter-type"));
  if (v("member-filter-status")) params.set("list_type", v("member-filter-status"));
  try {
    _membersData = await api(`/api/members?${params}`).then(r => r.json());
    renderMembers();
  } catch (e) { toast("โหลดรายชื่อสมาชิกไม่สำเร็จ", "error"); }
}

// คลิกหัวคอลัมน์ → toggle asc/desc แล้ว render ใหม่ (ไม่ยิง API)
function sortMembers(key) {
  if (_memberSort.key === key) {
    _memberSort.dir = _memberSort.dir === "asc" ? "desc" : "asc";
  } else {
    _memberSort = { key, dir: "asc" };
  }
  renderMembers();
}

// อัปเดตลูกศร ▲/▼ บนหัวตารางตามคอลัมน์ที่ sort อยู่
function updateMemberSortIndicators() {
  document.querySelectorAll('#tbl-members th[data-sort]').forEach(th => {
    const ind = th.querySelector('.sort-ind');
    if (!ind) return;
    if (th.dataset.sort === _memberSort.key) {
      ind.textContent = _memberSort.dir === "asc" ? "▲" : "▼";
      th.classList.add("sorted");
    } else {
      ind.textContent = "";
      th.classList.remove("sorted");
    }
  });
}

// กรอง + sort ข้อมูลที่โหลดไว้แล้ว แล้ววาดตาราง
function renderMembers() {
  const v = id => document.getElementById(id)?.value;
  let rows = _membersData.slice();

  // filter: มี/ไม่มีทะเบียน
  const plateF = v("member-filter-plate");
  if (plateF === "has")  rows = rows.filter(m => (m.plates || []).length > 0);
  if (plateF === "none") rows = rows.filter(m => (m.plates || []).length === 0);

  // filter: ประเภทรถ — เก็บสมาชิกที่มีทะเบียนอย่างน้อย 1 คันตรงประเภท (สมาชิกอาจมีหลายคัน
  // ต่างประเภทกัน เก็บไว้เพื่อไม่ให้ตกลิสต์เพราะรถอีกคันประเภทไม่ตรง)
  const vehF = v("member-filter-vehicle");
  if (vehF) {
    rows = rows.filter(m => (m.plates || []).some(p => p.vehicle_type === vehF));
  }

  // filter: หมดอายุ (ไม่มีวันหมดอายุ = ยังไม่หมด)
  const expF = v("member-filter-expiry");
  if (expF) {
    const now = Date.now();
    rows = rows.filter(m => {
      if (!m.valid_to) return expF === "valid";
      const t = new Date(m.valid_to).getTime();
      return expF === "expired" ? t < now : t >= now;
    });
  }

  // sort ตามคอลัมน์ที่เลือก
  const acc = _memberSortVal[_memberSort.key] || _memberSortVal.code;
  rows.sort((a, b) => {
    const x = acc(a), y = acc(b);
    const c = (typeof x === "number" && typeof y === "number")
      ? x - y
      : String(x).localeCompare(String(y), "th", { numeric: true });
    return _memberSort.dir === "asc" ? c : -c;
  });

  document.getElementById("members-count").textContent = rows.length;
  // แยกนับ "จำนวนรถ" (ไม่ใช่จำนวนสมาชิก) ตามประเภท — สมาชิก 1 คนอาจมีหลายทะเบียน
  let carCars = 0, mcCars = 0;
  rows.forEach(m => (m.plates || []).forEach(p => {
    if (p.vehicle_type === "motorcycle") mcCars++;
    else carCars++;   // ทะเบียนที่ไม่ได้ระบุประเภท ให้ถือเป็นรถยนต์ (ค่าเริ่มต้นระบบ)
  }));
  const cc = document.getElementById("members-count-car");
  const mm = document.getElementById("members-count-mc");
  if (cc) cc.textContent = carCars;
  if (mm) mm.textContent = mcCars;

  const tbody = document.getElementById("members-body");
  tbody.innerHTML = rows.map(m => {
      const plateChips = (m.plates || []).map(p =>
        `<span class="badge badge-allow" style="margin:1px" title="${p.vehicle_type === 'motorcycle' ? 'มอเตอร์ไซค์' : 'รถยนต์'}">${p.vehicle_type === 'motorcycle' ? '🏍️' : '🚗'} ${p.license_plate}</span>`
      ).join(" ") || `<span class="muted">—</span>`;
      const validTo = fmtDateDMY(m.valid_to);
      const typeBadge = ({
        vip:     '<span class="badge badge-allow" style="background:rgba(245,166,35,.15);color:var(--gold)">VIP</span>',
        member:  '<span class="badge badge-unknown">Member</span>',
        visitor: '<span class="badge badge-unknown">Visitor</span>',
      })[m.member_type] || "—";
      const statusBadge = m.list_type === "allow"
        ? '<span class="badge badge-allow">Allow</span>'
        : '<span class="badge badge-block">Block</span>';
      return `<tr>
        <td><b>${m.code}</b></td>
        <td>${m.full_name}</td>
        <td>${m.room || "—"}</td>
        <td>${m.id_card || "—"}</td>
        <td>${m.phone || "—"}</td>
        <td>${typeBadge}</td>
        <td>${plateChips}</td>
        <td>${statusBadge}</td>
        <td>${validTo}</td>
        <td>
          <button class="btn btn-secondary btn-sm" onclick="editMember(${m.id})">✏️</button>
          <button class="btn btn-danger btn-sm" onclick="delMember(${m.id})">🗑️</button>
        </td>
      </tr>`;
    }).join("") || `<tr><td colspan="10" style="text-align:center;padding:30px;color:var(--text-dim)">ไม่พบสมาชิกตามเงื่อนไข</td></tr>`;
  updateMemberSortIndicators();
}

function openMemberModal(member = null) {
  editingMemberId = member ? member.id : null;
  document.getElementById("member-modal-title").textContent =
    member ? `แก้ไขสมาชิก (${member.code})` : "เพิ่มสมาชิก";

  document.getElementById("mm-code").value = member?.code || "";
  document.getElementById("mm-fullname").value = member?.full_name || "";
  document.getElementById("mm-room").value = member?.room || "";
  document.getElementById("mm-address").value = member?.address || "";
  document.getElementById("mm-id-card").value = member?.id_card || "";
  document.getElementById("mm-card-no").value = member?.card_no || "";
  document.getElementById("mm-phone").value = member?.phone || "";
  document.getElementById("mm-email").value = member?.email || "";
  document.getElementById("mm-type").value = member?.member_type || "member";
  document.getElementById("mm-list-type").value = member?.list_type || "allow";
  document.getElementById("mm-valid-from").value = member?.valid_from ? member.valid_from.slice(0, 16) : "";
  document.getElementById("mm-valid-to").value = member?.valid_to ? member.valid_to.slice(0, 16) : "";
  document.getElementById("mm-note").value = member?.note || "";
  document.getElementById("mm-photo-file").value = "";

  // รูป
  const img = document.getElementById("mm-photo-preview");
  const ph = document.getElementById("mm-photo-placeholder");
  if (member?.photo_path) {
    img.src = member.photo_path + "?t=" + Date.now();
    img.style.display = "block"; ph.style.display = "none";
  } else {
    img.style.display = "none"; ph.style.display = "";
  }

  // ทะเบียน
  _memberPlates = (member?.plates || []).map(p => ({ ...p }));
  if (_memberPlates.length === 0) _memberPlates.push(emptyPlateRow());
  renderMemberPlates();

  document.getElementById("member-modal").classList.add("open");
}

function closeMemberModal() {
  document.getElementById("member-modal").classList.remove("open");
  editingMemberId = null;
  _memberPlates = [];
}

// สีรถมาตรฐาน 13 สี (ใช้ใน dropdown ฟอร์มทะเบียน)
const VEHICLE_COLORS = [
  "ขาว", "ดำ", "เทา", "เงิน", "แดง", "น้ำเงิน", "ฟ้า",
  "เขียว", "เหลือง", "ส้ม", "น้ำตาล", "ชมพู", "อื่นๆ",
];

function _colorOptions(sel) {
  let opts = `<option value="" ${!sel ? "selected" : ""}>—</option>`;
  // เผื่อค่าเดิมไม่อยู่ในลิสต์ (เช่น import มา) — คงไว้ไม่ให้หาย
  if (sel && !VEHICLE_COLORS.includes(sel)) {
    opts += `<option value="${sel}" selected>${sel}</option>`;
  }
  opts += VEHICLE_COLORS.map(
    c => `<option value="${c}" ${c === sel ? "selected" : ""}>${c}</option>`
  ).join("");
  return opts;
}

// ยุบ/ขยาย section ในฟอร์ม (accordion) — header ยังเห็นเป็นชั้นซ้อน
function toggleFormSection(h) {
  const body = h.nextElementSibling;
  const collapsed = h.classList.toggle("collapsed");
  if (body && body.classList.contains("section-body")) {
    body.style.display = collapsed ? "none" : "";
  }
}

function emptyPlateRow() {
  return { license_plate: "", province: "", vehicle_type: "car",
           vehicle_brand: "", vehicle_color: "" };
}

function renderMemberPlates() {
  const tbody = document.getElementById("mm-plates-body");
  tbody.innerHTML = _memberPlates.map((p, i) => `
    <tr>
      <td class="row-num">${i + 1}</td>
      <td><input type="text" value="${p.license_plate || ''}" placeholder="กข 1234"
                 oninput="updatePlateField(${i},'license_plate',this.value)" /></td>
      <td><input type="text" value="${p.province || ''}" placeholder="กรุงเทพฯ"
                 list="province-list"
                 oninput="updatePlateField(${i},'province',this.value)" /></td>
      <td>
        <select onchange="updatePlateField(${i},'vehicle_type',this.value)">
          <option value="car" ${p.vehicle_type === 'car' ? 'selected' : ''}>🚗 รถยนต์</option>
          <option value="motorcycle" ${p.vehicle_type === 'motorcycle' ? 'selected' : ''}>🏍️ มอเตอร์ไซค์</option>
        </select>
      </td>
      <td><input type="text" value="${p.vehicle_brand || ''}" placeholder="Toyota"
                 list="vehicle-brand-list"
                 oninput="updatePlateField(${i},'vehicle_brand',this.value)" /></td>
      <td>
        <select onchange="updatePlateField(${i},'vehicle_color',this.value)">
          ${_colorOptions(p.vehicle_color || "")}
        </select>
      </td>
      <td><button class="row-del" onclick="removeMemberPlateRow(${i})" title="ลบ">✕</button></td>
    </tr>`).join("");
  updateMemberCardField();
}

function updatePlateField(idx, key, val) {
  if (_memberPlates[idx]) _memberPlates[idx][key] = val;
  if (key === "vehicle_type") updateMemberCardField();
}

// ช่อง "เลขบัตร RFID" + ปุ่มอ่านบัตร โชว์เฉพาะเมื่อสมาชิกมีทะเบียนประเภทมอเตอร์ไซค์
// (รถยนต์ไม่ต้องมี — แต่คอลัมน์ card_no ใน DB ยังคงไว้เผื่ออนาคต)
function updateMemberCardField() {
  const show = _memberPlates.some(p => p.vehicle_type === "motorcycle");
  const lab = document.getElementById("mm-card-label");
  const wrap = document.getElementById("mm-card-wrap");
  if (lab) lab.style.display = show ? "" : "none";
  if (wrap) wrap.style.display = show ? "flex" : "none";
}

// ปุ่ม "อ่านบัตร" — โฟกัสช่องแล้วรอแตะบัตรที่เครื่อง ZKTeco CR20E
// (เครื่องอ่านพิมพ์เลขบัตรลงช่องที่โฟกัสอยู่โดยตรง — wedge จะไม่ดักเป็น trigger เพราะอยู่ใน input)
function readCardForMember() {
  const el = document.getElementById("mm-card-no");
  el.value = "";
  el.focus();
  toast("🏍️ แตะบัตรที่เครื่องอ่านได้เลย", "info");
}

function addMemberPlateRow() {
  _memberPlates.push(emptyPlateRow());
  renderMemberPlates();
}

function removeMemberPlateRow(idx) {
  _memberPlates.splice(idx, 1);
  if (_memberPlates.length === 0) _memberPlates.push(emptyPlateRow());
  renderMemberPlates();
}

async function editMember(id) {
  const m = await api(`/api/members/${id}`).then(r => r.json());
  openMemberModal(m);
}

async function delMember(id) {
  if (!confirm("ลบสมาชิกนี้? (ทะเบียนรถจะถูกปลดผูก ไม่ได้ถูกลบ)")) return;
  const res = await api(`/api/members/${id}`, { method: "DELETE" });
  if (res.ok) { toast("ลบสมาชิกสำเร็จ", "success"); loadMembers(); }
  else toast("ลบไม่สำเร็จ", "error");
}

async function submitMemberModal() {
  const full_name = document.getElementById("mm-fullname").value.trim();
  if (!full_name) { toast("กรุณากรอกชื่อ-สกุล", "error"); return; }

  const cleanPlates = _memberPlates
    .filter(p => (p.license_plate || "").trim())
    .map(p => ({
      license_plate: p.license_plate.trim(),
      province: p.province || null,
      vehicle_type: p.vehicle_type || null,
      vehicle_brand: p.vehicle_brand || null,
      vehicle_color: p.vehicle_color || null,
      note: p.note || null,
    }));

  const payload = {
    full_name,
    room: document.getElementById("mm-room").value || null,
    address: document.getElementById("mm-address").value || null,
    id_card: document.getElementById("mm-id-card").value || null,
    card_no: document.getElementById("mm-card-no").value.trim() || null,
    email: document.getElementById("mm-email").value || null,
    phone: document.getElementById("mm-phone").value || null,
    member_type: document.getElementById("mm-type").value,
    list_type: document.getElementById("mm-list-type").value,
    valid_from: document.getElementById("mm-valid-from").value || null,
    valid_to: document.getElementById("mm-valid-to").value || null,
    note: document.getElementById("mm-note").value || null,
    is_active: true,
    plates: cleanPlates,
  };

  try {
    const url = editingMemberId ? `/api/members/${editingMemberId}` : "/api/members";
    const method = editingMemberId ? "PUT" : "POST";
    const res = await api(url, { method, body: JSON.stringify(payload) });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "บันทึกไม่สำเร็จ");
    }
    const saved = await res.json();

    // ถ้ามีไฟล์รูป → upload หลัง create
    const file = document.getElementById("mm-photo-file").files[0];
    if (file) {
      const fd = new FormData();
      fd.append("file", file);
      const token = getToken();
      await fetch(`/api/members/${saved.id}/photo`, {
        method: "POST",
        headers: token ? { Authorization: "Bearer " + token } : {},
        body: fd,
      });
    }

    toast(editingMemberId ? "แก้ไขสมาชิกสำเร็จ" : "เพิ่มสมาชิกสำเร็จ", "success");
    closeMemberModal();
    loadMembers();
  } catch (e) { toast(e.message, "error"); }
}

// preview รูปที่เลือกก่อน upload
function onMemberPhotoChange(ev) {
  const file = ev.target.files[0];
  if (!file) return;
  const img = document.getElementById("mm-photo-preview");
  const ph = document.getElementById("mm-photo-placeholder");
  img.src = URL.createObjectURL(file);
  img.style.display = "block";
  ph.style.display = "none";
}

// ============================================================
// USER MANAGEMENT CRUD (admin, req 4)
// ============================================================
let editingUserId = null;
const ROLE_LABEL = { admin: "ผู้ดูแลระบบ", user: "พนักงาน" };

async function loadUsers() {
  try {
    const data = await api("/api/auth/users").then(r => r.json());
    const tbody = document.getElementById("users-body");
    tbody.innerHTML = data.map(u => {
      const last = fmtDateTimeDMY(u.last_login);
      const roleBadge = u.role === "admin"
        ? '<span class="badge badge-allow">Admin</span>'
        : '<span class="badge badge-unknown">User</span>';
      const statusBadge = u.is_active
        ? '<span class="badge badge-gate-open">ใช้งาน</span>'
        : '<span class="badge badge-block">ปิด</span>';
      return `<tr>
        <td><b>${u.username}</b></td>
        <td>${u.full_name || "—"}</td>
        <td>${roleBadge}</td>
        <td>${SHIFT_LABEL[u.shift] || u.shift}</td>
        <td>${statusBadge}</td>
        <td>${last}</td>
        <td>
          <button class="btn btn-secondary btn-sm" onclick='editUser(${JSON.stringify(u)})'>✏️</button>
          <button class="btn btn-danger btn-sm" onclick="delUser(${u.id})">🗑️</button>
        </td>
      </tr>`;
    }).join("") ||
      `<tr><td colspan="7" style="text-align:center;padding:30px;color:var(--text-dim)">ยังไม่มีผู้ใช้</td></tr>`;
  } catch (e) { toast("โหลดรายชื่อผู้ใช้ไม่สำเร็จ", "error"); }
}

function openUserModal(user = null) {
  editingUserId = user ? user.id : null;
  document.getElementById("user-modal-title").textContent = user ? "แก้ไขผู้ใช้" : "เพิ่มผู้ใช้";
  document.getElementById("u-username").value = user?.username || "";
  document.getElementById("u-username").disabled = !!user;
  document.getElementById("u-password").value = "";
  document.getElementById("u-pass-label").textContent = user ? "รหัสผ่านใหม่ (เว้นว่าง = ไม่เปลี่ยน)" : "รหัสผ่าน *";
  document.getElementById("u-fullname").value = user?.full_name || "";
  document.getElementById("u-role").value = user?.role || "user";
  document.getElementById("u-shift").value = user?.shift || "day";
  document.getElementById("u-active").value = user ? String(user.is_active) : "true";
  document.getElementById("user-modal").classList.add("open");
}
function closeUserModal() {
  document.getElementById("user-modal").classList.remove("open");
  editingUserId = null;
}
function editUser(u) { openUserModal(u); }

async function submitUserModal() {
  const username = document.getElementById("u-username").value.trim();
  const password = document.getElementById("u-password").value;
  const payload = {
    full_name: document.getElementById("u-fullname").value || null,
    role: document.getElementById("u-role").value,
    shift: document.getElementById("u-shift").value,
    is_active: document.getElementById("u-active").value === "true",
  };
  try {
    let res;
    if (editingUserId) {
      if (password) payload.password = password;
      res = await api(`/api/auth/users/${editingUserId}`, { method: "PUT", body: JSON.stringify(payload) });
    } else {
      if (!username) { toast("กรุณากรอกชื่อผู้ใช้", "error"); return; }
      if (!password) { toast("กรุณากรอกรหัสผ่าน", "error"); return; }
      res = await api("/api/auth/users", {
        method: "POST",
        body: JSON.stringify({ username, password, ...payload }),
      });
    }
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "บันทึกไม่สำเร็จ");
    }
    toast(editingUserId ? "แก้ไขผู้ใช้สำเร็จ" : "เพิ่มผู้ใช้สำเร็จ", "success");
    closeUserModal();
    loadUsers();
  } catch (e) { toast(e.message, "error"); }
}

async function delUser(id) {
  if (!confirm("ยืนยันลบผู้ใช้นี้?")) return;
  const res = await api("/api/auth/users/" + id, { method: "DELETE" });
  if (res.ok) { toast("ลบสำเร็จ", "success"); loadUsers(); }
  else {
    const d = await res.json().catch(() => ({}));
    toast(d.detail || "ลบไม่สำเร็จ", "error");
  }
}

// ============================================================
// SITE / PARKING LOT — ตั้งค่าลานจอด (admin)
// ============================================================
let _siteSyncReceipt = true;

async function loadSiteConfig() {
  try {
    // โหลด site config + parking status (used/capacity) ขนานกัน
    const [site, status] = await Promise.all([
      api("/api/settings/site").then(r => r.json()),
      api("/api/parking/status").then(r => r.json()).catch(() => null),
    ]);

    document.getElementById("sc-name").value = site.site_name || "";
    document.getElementById("sc-address").value = site.address || "";
    document.getElementById("sc-phone").value = site.phone || "";
    document.getElementById("sc-tax").value = site.tax_id || "";
    document.getElementById("sc-cap-car").value = site.capacity_car ?? 100;
    document.getElementById("sc-cap-mc").value = site.capacity_motorcycle ?? 50;
    setSiteSync(!!site.sync_receipt_name);
    document.getElementById("sc-open-time").value = site.lot_open_time || "06:00";
    document.getElementById("sc-close-time").value = site.lot_close_time || "22:00";
    setLotHours(!!site.lot_hours_enabled);

    if (status) {
      const usedCar = status.car?.occupied || 0;
      const usedMc = status.motorcycle?.occupied || 0;
      const capCar = status.car?.capacity || site.capacity_car || 0;
      const capMc = status.motorcycle?.capacity || site.capacity_motorcycle || 0;
      const avail = Math.max(0, (capCar - usedCar)) + Math.max(0, (capMc - usedMc));
      document.getElementById("sc-used-car").textContent = usedCar;
      document.getElementById("sc-cap-car-stat").textContent = capCar;
      document.getElementById("sc-used-mc").textContent = usedMc;
      document.getElementById("sc-cap-mc-stat").textContent = capMc;
      document.getElementById("sc-available").textContent = avail;
    }
  } catch (e) {
    toast("โหลดการตั้งค่าลานจอดไม่สำเร็จ: " + e.message, "error");
  }
}

function setSiteSync(active) {
  _siteSyncReceipt = !!active;
  document.getElementById("sc-sync-yes").classList.toggle("active", _siteSyncReceipt);
  document.getElementById("sc-sync-no").classList.toggle("active", !_siteSyncReceipt);
}

let _lotHoursEnabled = false;
function setLotHours(active) {
  _lotHoursEnabled = !!active;
  document.getElementById("sc-hours-on").classList.toggle("active", _lotHoursEnabled);
  document.getElementById("sc-hours-off").classList.toggle("active", !_lotHoursEnabled);
}

async function saveSiteConfig() {
  const name = document.getElementById("sc-name").value.trim();
  if (!name) { toast("กรุณากรอกชื่อสถานที่", "warn"); return; }

  const payload = {
    site_name: name,
    address: document.getElementById("sc-address").value.trim(),
    phone: document.getElementById("sc-phone").value.trim(),
    tax_id: document.getElementById("sc-tax").value.trim(),
    capacity_car: parseInt(document.getElementById("sc-cap-car").value) || 0,
    capacity_motorcycle: parseInt(document.getElementById("sc-cap-mc").value) || 0,
    sync_receipt_name: _siteSyncReceipt,
    lot_hours_enabled: _lotHoursEnabled,
    lot_open_time: document.getElementById("sc-open-time").value || "06:00",
    lot_close_time: document.getElementById("sc-close-time").value || "22:00",
  };
  try {
    const res = await api("/api/settings/site", {
      method: "PUT", body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "บันทึกไม่สำเร็จ");
    }
    toast("บันทึกการตั้งค่าลานจอดสำเร็จ ✅", "success");
    if (_siteSyncReceipt) toast("ชื่อในใบเสร็จถูกอัปเดตเป็น \"" + name + "\"", "info");
    loadSiteConfig();
  } catch (e) { toast(e.message, "error"); }
}

// ============================================================
// OVERDUE — สมาชิกค้างชำระค่าจอด (admin)
// ============================================================
let _overdueData = { items: [], summary: {}, monthly_fee: 0 };
let _paymentMember = null;          // member currently being paid
let _paymentSelectedPeriods = [];   // ["YYYY-MM", ...]

async function loadOverdue() {
  const filter = document.getElementById("od-filter")?.value || "overdue";
  const only = filter === "overdue";
  try {
    const res = await api(`/api/admin/overdue?only_overdue=${only}`);
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    _overdueData = data;

    document.getElementById("od-total-members").textContent = (data.summary.total_members || 0).toLocaleString();
    document.getElementById("od-overdue-count").textContent = (data.summary.overdue_count || 0).toLocaleString();
    document.getElementById("od-total-owed").textContent = Math.round(data.summary.total_owed || 0).toLocaleString();
    document.getElementById("od-monthly-fee").textContent = Math.round(data.monthly_fee || 0).toLocaleString();

    const tbody = document.getElementById("overdue-body");
    const items = data.items || [];
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="9" style="text-align:center;padding:36px;color:var(--text-dim)">${
        only ? '🎉 ไม่มีสมาชิกค้างชำระ — ทุกคนชำระครบแล้ว' : 'ยังไม่มีสมาชิกระดับ Member ในระบบ'
      }</td></tr>`;
      return;
    }
    tbody.innerHTML = items.map(m => {
      const statusBadge = m.is_overdue
        ? '<span class="badge badge-block">ระงับ → Visitor</span>'
        : '<span class="badge badge-allow">ปกติ</span>';
      return `<tr>
        <td><b>${m.code}</b></td>
        <td>${m.full_name || '—'}</td>
        <td>${m.room || '—'}</td>
        <td>${m.phone || '—'}</td>
        <td><span class="muted" style="font-family:monospace">${m.paid_through || 'ยังไม่เคยชำระ'}</span></td>
        <td style="text-align:center"><b style="color:${m.months_overdue ? '#ef4444' : ''}">${m.months_overdue || 0}</b></td>
        <td><b style="color:${m.is_overdue ? '#ef4444' : ''}">${Math.round(m.owed_amount || 0).toLocaleString()}</b></td>
        <td>${statusBadge}</td>
        <td>
          <button class="btn btn-success btn-sm" onclick="openPaymentModal(${m.id})">💰 รับเงิน</button>
          <button class="btn btn-secondary btn-sm" onclick="openPaymentHistoryForMember(${m.id})">📜</button>
        </td>
      </tr>`;
    }).join("");
  } catch (e) {
    toast("โหลดรายการค้างชำระไม่สำเร็จ: " + e.message, "error");
  }
}

function openPaymentModal(memberId) {
  const m = _overdueData.items.find(x => x.id === memberId);
  if (!m) { toast("ไม่พบสมาชิก", "error"); return; }
  _paymentMember = m;
  _paymentSelectedPeriods = [];

  document.getElementById("pm-code").value = m.code;
  document.getElementById("pm-name").value = m.full_name || "";
  document.getElementById("pm-room").value = `${m.room || '-'}  /  ${m.phone || '-'}`;
  document.getElementById("pm-last-paid").value = m.paid_through || "ยังไม่เคยชำระ";
  document.getElementById("pm-owed").value = `${Math.round(m.owed_amount).toLocaleString()} บาท (${m.months_overdue} เดือน)`;
  document.getElementById("pm-amount").value = Math.round(m.monthly_fee || _overdueData.monthly_fee || 0);
  document.getElementById("pm-slip").value = "";
  document.getElementById("pm-note").value = "";

  renderPaymentPeriods(m);
  recalcPaymentTotal();

  document.getElementById("pm-amount").oninput = recalcPaymentTotal;
  document.getElementById("payment-modal").classList.add("open");
}

function closePaymentModal() {
  document.getElementById("payment-modal").classList.remove("open");
  _paymentMember = null;
  _paymentSelectedPeriods = [];
}

function renderPaymentPeriods(m) {
  // สร้าง list ของงวดที่ค้าง — จาก paid_through+1 ถึง current_period
  // ถ้าไม่เคยชำระ → จาก paid_through ไม่มี → ใช้ created period (backend คำนวณมาให้แล้วใน months_overdue)
  const periods = _generateOverduePeriods(m);
  const wrap = document.getElementById("pm-periods");
  if (!periods.length) {
    wrap.innerHTML = `<div class="muted" style="text-align:center;padding:14px">ไม่มีงวดค้าง — สามารถชำระล่วงหน้าได้</div>`;
    // เพิ่มงวดถัดไป (next month) ให้เลือกได้
    const next = _nextPeriod(m.current_period);
    wrap.innerHTML = `
      <div class="period-chip period-future" data-period="${next}" onclick="togglePaymentPeriod('${next}')">
        ${_periodLabel(next)} <small>(งวดถัดไป)</small>
      </div>`;
    return;
  }
  wrap.innerHTML = periods.map(p => `
    <div class="period-chip period-overdue" data-period="${p}" onclick="togglePaymentPeriod('${p}')">
      ${_periodLabel(p)}
    </div>`).join("");
  // auto-select ทุกงวดค้าง
  periods.forEach(p => togglePaymentPeriod(p, true));
}

function _generateOverduePeriods(m) {
  // ถ้าค้าง → period จาก (paid_through+1) ถึง current_period
  // ถ้าไม่เคย paid → ทั้งจาก member.created period ถึง current (backend ให้ months_overdue)
  const out = [];
  if (!m.is_overdue) return out;
  let start = m.paid_through ? _nextPeriod(m.paid_through) : null;
  const cur = m.current_period;
  if (!start) {
    // generate by working back from current by months_overdue-1
    const [y, mo] = cur.split("-").map(Number);
    const total = m.months_overdue;
    for (let i = total - 1; i >= 0; i--) {
      let yy = y, mm = mo - i;
      while (mm <= 0) { mm += 12; yy -= 1; }
      out.push(`${yy}-${String(mm).padStart(2,'0')}`);
    }
    return out;
  }
  // จาก start → cur
  let p = start;
  let safety = 0;
  while (p <= cur && safety++ < 60) {
    out.push(p);
    p = _nextPeriod(p);
  }
  return out;
}

function _nextPeriod(period) {
  const [y, m] = period.split("-").map(Number);
  const nm = m === 12 ? 1 : m + 1;
  const ny = m === 12 ? y + 1 : y;
  return `${ny}-${String(nm).padStart(2,'0')}`;
}

function _periodLabel(period) {
  const months = ["ม.ค.","ก.พ.","มี.ค.","เม.ย.","พ.ค.","มิ.ย.","ก.ค.","ส.ค.","ก.ย.","ต.ค.","พ.ย.","ธ.ค."];
  const [y, m] = period.split("-").map(Number);
  return `${months[m-1]} ${y + 543}`;
}

function togglePaymentPeriod(period, forceSelect) {
  const el = document.querySelector(`.period-chip[data-period="${period}"]`);
  if (!el) return;
  const idx = _paymentSelectedPeriods.indexOf(period);
  if (forceSelect === true || idx === -1) {
    if (idx === -1) _paymentSelectedPeriods.push(period);
    el.classList.add("selected");
  } else {
    _paymentSelectedPeriods.splice(idx, 1);
    el.classList.remove("selected");
  }
  recalcPaymentTotal();
}

function recalcPaymentTotal() {
  const amt = parseFloat(document.getElementById("pm-amount").value) || 0;
  const total = amt * _paymentSelectedPeriods.length;
  document.getElementById("pm-total").textContent =
    `${Math.round(total).toLocaleString()} บาท · ${_paymentSelectedPeriods.length} งวด`;
}

async function savePaymentModal() {
  if (!_paymentMember) return;
  if (!_paymentSelectedPeriods.length) {
    toast("กรุณาเลือกงวดอย่างน้อย 1 งวด", "warn"); return;
  }
  const amt = parseFloat(document.getElementById("pm-amount").value) || 0;
  if (amt <= 0) { toast("กรุณากรอกค่าจอด/เดือน", "warn"); return; }

  const payload = {
    periods: [..._paymentSelectedPeriods].sort(),
    amount_per_period: amt,
    slip_no: document.getElementById("pm-slip").value.trim() || null,
    note: document.getElementById("pm-note").value.trim() || null,
  };
  try {
    const res = await api(`/api/admin/members/${_paymentMember.id}/payments`, {
      method: "POST", body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "บันทึกไม่สำเร็จ");
    }
    const result = await res.json();
    const msg = `บันทึกสำเร็จ ${result.saved_periods.length} งวด · ${Math.round(result.total_paid).toLocaleString()} บาท`;
    toast(msg, "success");
    if (result.skipped_periods.length) {
      toast(`งวดที่ข้าม (เคยจ่ายแล้ว): ${result.skipped_periods.join(", ")}`, "warn");
    }
    closePaymentModal();
    loadOverdue();
  } catch (e) { toast(e.message, "error"); }
}

async function openPaymentHistoryForMember(memberId) {
  const m = _overdueData.items.find(x => x.id === memberId);
  if (!m) return;
  _paymentMember = m;
  await openPaymentHistory();
}

async function openPaymentHistory() {
  if (!_paymentMember) return;
  const m = _paymentMember;
  document.getElementById("ph-name").textContent = `${m.code} — ${m.full_name}`;
  try {
    const res = await api(`/api/admin/members/${m.id}/payments`);
    if (!res.ok) throw new Error("HTTP " + res.status);
    const list = await res.json();
    const tbody = document.getElementById("payment-history-body");
    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;padding:24px;color:var(--text-dim)">ยังไม่มีประวัติการชำระ</td></tr>`;
    } else {
      tbody.innerHTML = list.map(p => `
        <tr>
          <td><b>${_periodLabel(p.period)}</b></td>
          <td>${Math.round(p.amount).toLocaleString()}</td>
          <td><span class="muted" style="font-family:monospace">${fmtDateTimeDMY(p.paid_at)}</span></td>
          <td>${p.paid_by || '—'}</td>
          <td>${p.slip_no || '—'}</td>
          <td>${p.note || '—'}</td>
          <td><button class="btn btn-danger btn-sm" onclick="deletePayment(${m.id},${p.id})">🗑️</button></td>
        </tr>`).join("");
    }
    document.getElementById("payment-history-modal").classList.add("open");
  } catch (e) { toast("โหลดประวัติไม่สำเร็จ: " + e.message, "error"); }
}

async function deletePayment(memberId, paymentId) {
  if (!confirm("ลบรายการชำระนี้?")) return;
  try {
    const res = await api(`/api/admin/members/${memberId}/payments/${paymentId}`, { method: "DELETE" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    toast("ลบสำเร็จ", "success");
    openPaymentHistory();   // reload list
    loadOverdue();
  } catch (e) { toast(e.message, "error"); }
}

// ============================================================
// STAMPS — ตราประทับ (admin) — CRUD แบบ modal
// ============================================================
let _stampList = [];
let _stampEditingId = null;
let _stampActive = true;

async function loadStamps() {
  try {
    const res = await api("/api/admin/stamps");
    if (!res.ok) throw new Error("HTTP " + res.status);
    _stampList = await res.json();
    renderStampTable();
  } catch (e) {
    toast("โหลดตราประทับไม่สำเร็จ: " + e.message, "error");
  }
}

function renderStampTable() {
  const tbody = document.getElementById("stamps-body");
  if (!_stampList.length) {
    tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;padding:30px;color:var(--text-dim)">ยังไม่มีตราประทับ — กด "+ เพิ่มตราประทับ" เพื่อสร้างใหม่</td></tr>`;
    return;
  }
  tbody.innerHTML = _stampList.map(s => `
    <tr>
      <td><b>${s.code}</b></td>
      <td>${s.short_name}</td>
      <td>${s.full_name}</td>
      <td style="text-align:center">${(s.free_hours || 0)}</td>
      <td>${s.is_active
        ? '<span class="badge badge-allow">ใช้งาน</span>'
        : '<span class="badge badge-block">ปิด</span>'}</td>
      <td><span class="muted" style="font-family:monospace;font-size:12px">${fmtDateTimeDMY(s.updated_at)}</span></td>
      <td>
        <button class="btn btn-secondary btn-sm" onclick="openStampModal(${s.id})">✎ แก้ไข</button>
        <button class="btn btn-danger btn-sm" onclick="deleteStamp(${s.id})">🗑️ ลบ</button>
      </td>
    </tr>`).join("");
}

function openStampModal(id) {
  _stampEditingId = id || null;
  const s = id ? _stampList.find(x => x.id === id) : null;
  document.getElementById("stamp-modal-title").textContent =
    s ? `แก้ไขตราประทับ — ${s.code}` : "เพิ่มตราประทับ";
  document.getElementById("st-code").value = s?.code || "";
  document.getElementById("st-short").value = s?.short_name || "";
  document.getElementById("st-full").value = s?.full_name || "";
  document.getElementById("st-hours").value = s?.free_hours ?? 1;
  document.getElementById("st-note").value = s?.note || "";
  setStampActive(s ? !!s.is_active : true);
  // โลโก้ตรา
  document.getElementById("st-logo-file").value = "";
  const lp = document.getElementById("st-logo-preview");
  if (s?.logo_path) { lp.src = s.logo_path + "?t=" + Date.now(); lp.style.display = "block"; }
  else { lp.src = ""; lp.style.display = "none"; }
  document.getElementById("stamp-modal").classList.add("open");
  setTimeout(() => document.getElementById("st-code").focus(), 50);
}

function closeStampModal() {
  document.getElementById("stamp-modal").classList.remove("open");
  _stampEditingId = null;
}

function setStampActive(active) {
  _stampActive = !!active;
  document.getElementById("st-active-yes").classList.toggle("active", _stampActive);
  document.getElementById("st-active-no").classList.toggle("active", !_stampActive);
}

async function saveStampModal() {
  const code = document.getElementById("st-code").value.trim();
  const short_name = document.getElementById("st-short").value.trim();
  const full_name = document.getElementById("st-full").value.trim();
  const hours = parseFloat(document.getElementById("st-hours").value) || 0;
  const note = document.getElementById("st-note").value.trim() || null;

  if (!code) { toast("กรุณากรอกรหัสตราประทับ", "warn"); return; }
  if (!short_name) { toast("กรุณากรอกชื่อย่อ", "warn"); return; }
  if (!full_name) { toast("กรุณากรอกชื่อเต็ม", "warn"); return; }

  const payload = {
    code, short_name, full_name,
    free_hours: hours, is_active: _stampActive, note,
  };
  try {
    const url = _stampEditingId
      ? `/api/admin/stamps/${_stampEditingId}`
      : "/api/admin/stamps";
    const method = _stampEditingId ? "PUT" : "POST";
    const res = await api(url, { method, body: JSON.stringify(payload) });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "บันทึกไม่สำเร็จ");
    }
    const saved = await res.json().catch(() => ({}));
    // อัปโหลดโลโก้ (ถ้าเลือกไฟล์) — ใช้ id ของตราที่เพิ่งบันทึก
    const file = document.getElementById("st-logo-file").files[0];
    const sid = _stampEditingId || saved.id;
    if (file && sid) {
      const fd = new FormData(); fd.append("file", file);
      await api(`/api/admin/stamps/${sid}/logo`, { method: "POST", body: fd });
    }
    toast(_stampEditingId ? "แก้ไขตราประทับสำเร็จ" : "เพิ่มตราประทับสำเร็จ", "success");
    closeStampModal();
    await loadStamps();
  } catch (e) { toast(e.message, "error"); }
}

async function deleteStamp(id) {
  const s = _stampList.find(x => x.id === id);
  if (!s) return;
  if (!confirm(`ยืนยันลบตราประทับ "${s.code} - ${s.short_name}"?`)) return;
  try {
    const res = await api(`/api/admin/stamps/${id}`, { method: "DELETE" });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "ลบไม่สำเร็จ");
    }
    toast("ลบตราประทับสำเร็จ", "success");
    await loadStamps();
  } catch (e) { toast(e.message, "error"); }
}

// ============================================================
// TRANSACTIONS — รายงานสลิปขาออก/ธุรกรรม (admin)
// ============================================================
let _txnList = [];

async function loadTransactions() {
  const params = new URLSearchParams();
  const start = document.getElementById("tr-start")?.value;
  const end = document.getElementById("tr-end")?.value;
  if (start) params.set("start", start + "T00:00:00");
  if (end) params.set("end", end + "T23:59:59");
  params.set("limit", "1000");
  try {
    const res = await api(`/api/cashier/transactions?${params}`);
    if (!res.ok) throw new Error("HTTP " + res.status);
    const list = await res.json();
    _txnList = list;   // เก็บไว้ให้ปุ่มพิมพ์ใบเสร็จย้อนหลังใช้

    let totFee = 0, totDisc = 0, totNet = 0;
    list.forEach(t => {
      totFee += Number(t.fee || 0);
      totDisc += Number(t.discount || 0);
      totNet += Number(t.net_fee != null ? t.net_fee : (t.fee || 0) - (t.discount || 0));
    });
    document.getElementById("tr-count").textContent = list.length.toLocaleString();
    document.getElementById("tr-total-fee").textContent = Math.round(totFee).toLocaleString();
    document.getElementById("tr-total-discount").textContent = Math.round(totDisc).toLocaleString();
    document.getElementById("tr-total-net").textContent = Math.round(totNet).toLocaleString();

    const tbody = document.getElementById("transactions-body");
    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="14" style="text-align:center;padding:30px;color:var(--text-dim)">ยังไม่มีธุรกรรมในช่วงนี้</td></tr>`;
      return;
    }
    const VL = { car: "🚗 รถยนต์", motorcycle: "🏍️ มอ’ไซค์" };
    const ML = { vip: "VIP", member: "Member", visitor: "Visitor" };
    tbody.innerHTML = list.map((t, idx) => {
      const net = t.net_fee != null ? t.net_fee : (t.fee || 0) - (t.discount || 0);
      const dur = `${Math.floor((t.duration_min || 0)/60)}ช ${(t.duration_min || 0)%60}น`;
      const stamp = t.stamp_code
        ? `<span class="muted">${t.stamp_code}</span> ${t.stamp_name || ''}`
        : '—';
      return `<tr>
        <td><b>${t.slip_no}</b></td>
        <td><span class="muted" style="font-family:monospace;font-size:12px">${fmtDateTimeDMY(t.created_at)}</span></td>
        <td><b>${t.license_plate}</b></td>
        <td>${VL[t.vehicle_type] || t.vehicle_type || '—'}</td>
        <td>${ML[t.member_level] || t.member_level}</td>
        <td><span class="muted">${dur}</span></td>
        <td>${Math.round(t.fee || 0).toLocaleString()}</td>
        <td>${stamp}</td>
        <td style="color:${t.discount > 0 ? '#ef4444' : ''}">${Math.round(t.discount || 0).toLocaleString()}</td>
        <td><b style="color:var(--gold)">${Math.round(net).toLocaleString()}</b></td>
        <td>${t.received != null ? Math.round(t.received).toLocaleString() : '—'}</td>
        <td>${t.paid_by || '—'}</td>
        <td>${t.shift === 'night' ? '🌙 ดึก' : '🌞 เช้า'}</td>
        <td><button class="btn btn-secondary btn-sm" onclick="reprintReceipt(_txnList[${idx}])" title="พิมพ์ใบเสร็จย้อนหลัง">🖨️ พิมพ์</button></td>
      </tr>`;
    }).join("");
  } catch (e) {
    toast("โหลดรายงานธุรกรรมไม่สำเร็จ: " + e.message, "error");
  }
}

// ============================================================
// MONTHLY REPORT — ยอดค่าจอดรายเดือน (admin)
// ============================================================
function _populateYearSelect() {
  const sel = document.getElementById("mr-year");
  if (!sel || sel.options.length) return;
  const now = new Date().getFullYear();
  for (let y = now; y >= now - 5; y--) {
    const opt = document.createElement("option");
    opt.value = y;
    opt.textContent = `${y} (พ.ศ. ${y + 543})`;
    sel.appendChild(opt);
  }
  sel.value = now;
}

// =================================================================
// รายงานตราประทับ (ร้านพันธมิตร) — แยก วัน/เดือน/ปี + เลือกตรา + ปริ้นแนบโลโก้
// =================================================================
let _SR_GRAN = "month";
let _srData = null;

function setSrGran(g) {
  _SR_GRAN = g;
  const lbl = { day: "รายวัน", month: "รายเดือน", year: "รายปี" }[g] || "";
  const t = document.getElementById("sr-title");
  if (t) t.textContent = "รายงานตราประทับ — " + lbl;
  document.getElementById("sr-date").style.display = g === "day" ? "" : "none";
  document.getElementById("sr-month").style.display = g === "month" ? "" : "none";
  document.getElementById("sr-year").style.display = (g === "month" || g === "year") ? "" : "none";
  loadStampReport();
}

async function _srPopulate() {
  const sel = document.getElementById("sr-stamp");
  if (sel && !sel.dataset.loaded) {
    try {
      const stamps = await api("/api/admin/stamps").then(r => r.json());
      sel.innerHTML = `<option value="all">ทุกตรา</option>` +
        stamps.map(s => `<option value="${s.code}">${s.code} · ${s.short_name}</option>`).join("");
      sel.dataset.loaded = "1";
    } catch { /* ignore */ }
  }
  const ysel = document.getElementById("sr-year");
  if (ysel && !ysel.options.length) {
    const yNow = new Date().getFullYear();
    for (let y = yNow; y >= yNow - 5; y--) ysel.innerHTML += `<option value="${y}">${y + 543}</option>`;
  }
  const msel = document.getElementById("sr-month");
  if (msel && !msel.options.length) {
    const M = ["", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."];
    for (let m = 1; m <= 12; m++) msel.innerHTML += `<option value="${m}">${M[m]}</option>`;
    msel.value = new Date().getMonth() + 1;
  }
  const dsel = document.getElementById("sr-date");
  if (dsel && !dsel.value) dsel.value = new Date().toISOString().slice(0, 10);
}

function _srParams() {
  const p = new URLSearchParams();
  p.set("granularity", _SR_GRAN);
  p.set("stamp_code", document.getElementById("sr-stamp").value || "all");
  if (_SR_GRAN === "day") {
    p.set("date", document.getElementById("sr-date").value);
  } else {
    p.set("year", document.getElementById("sr-year").value);
    if (_SR_GRAN === "month") p.set("month", document.getElementById("sr-month").value);
  }
  return p.toString();
}

function _fmtDur(min) {
  min = Math.round(min || 0);
  const h = Math.floor(min / 60), m = min % 60;
  return h ? `${h} ชม. ${m} น.` : `${m} น.`;
}

async function loadStampReport() {
  await _srPopulate();
  try {
    const data = await api("/api/cashier/stamp-report?" + _srParams()).then(r => r.json());
    _srData = data;
    const g = data.grand || {};
    document.getElementById("sr-count").textContent = (g.count || 0).toLocaleString();
    document.getElementById("sr-duration").textContent = ((g.total_duration_min || 0) / 60).toFixed(1);
    document.getElementById("sr-discount").textContent = Math.round(g.total_discount || 0).toLocaleString();
    document.getElementById("sr-net").textContent = Math.round(g.total_net || 0).toLocaleString();
    document.getElementById("sr-generated").textContent =
      `ช่วง: ${data.period_label} · ออกเมื่อ ${fmtDateTimeTH(data.generated_at)}`;

    const rows = data.rows || [];
    document.getElementById("sr-body").innerHTML = rows.map((r, i) => `
      <tr>
        <td>${i + 1}</td>
        <td><b>${r.license_plate}</b></td>
        <td>${r.vehicle_type === "motorcycle" ? "🏍️" : "🚗"}</td>
        <td>${r.entry_time ? fmtDateTimeTH(r.entry_time) : "—"}</td>
        <td>${r.exit_time ? fmtDateTimeTH(r.exit_time) : "—"}</td>
        <td>${_fmtDur(r.duration_min)}</td>
        <td><span class="muted">${r.stamp_code}</span> ${r.stamp_name || ""}</td>
        <td>${Math.round(r.fee).toLocaleString()}</td>
        <td>${Math.round(r.discount).toLocaleString()}</td>
        <td><b>${Math.round(r.net_fee).toLocaleString()}</b></td>
      </tr>`).join("") ||
      `<tr><td colspan="10" style="text-align:center;padding:30px;color:var(--text-dim)">ไม่มีรายการใช้ตราในช่วงนี้</td></tr>`;
    document.getElementById("sr-foot").innerHTML = rows.length ? `
      <tr style="font-weight:700;background:rgba(255,255,255,.05)">
        <td colspan="5" style="text-align:right">รวมการจอด ${g.count} คัน</td>
        <td>${_fmtDur(g.total_duration_min)}</td>
        <td style="text-align:right">ยอดรวม →</td>
        <td>${Math.round(g.total_fee).toLocaleString()}</td>
        <td>${Math.round(g.total_discount).toLocaleString()}</td>
        <td>${Math.round(g.total_net).toLocaleString()}</td>
      </tr>` : "";
  } catch (e) {
    toast("โหลดรายงานตราประทับไม่สำเร็จ: " + e.message, "error");
  }
}

function printStampReport() {
  if (!_srData) { toast("ยังไม่มีข้อมูล — กดดูรายงานก่อน", "error"); return; }
  const d = _srData, g = d.grand || {}, rows = d.rows || [], stamp = d.stamp;
  const logo = (stamp && stamp.logo_path)
    ? `<img src="${location.origin}${stamp.logo_path}" style="max-height:90px;max-width:160px" />` : "";
  const title = stamp ? `รายงานตราประทับ — ${stamp.full_name}` : "รายงานตราประทับ (ทุกตรา)";
  const rowsHtml = rows.map((r, i) => `<tr>
    <td>${i + 1}</td><td>${r.license_plate}</td>
    <td>${r.entry_time ? fmtDateTimeTH(r.entry_time) : "-"}</td>
    <td>${r.exit_time ? fmtDateTimeTH(r.exit_time) : "-"}</td>
    <td>${_fmtDur(r.duration_min)}</td>
    <td style="text-align:right">${Math.round(r.fee).toLocaleString()}</td>
    <td style="text-align:right">${Math.round(r.discount).toLocaleString()}</td>
    <td style="text-align:right">${Math.round(r.net_fee).toLocaleString()}</td>
  </tr>`).join("");
  const w = window.open("", "_blank", "width=920,height=720");
  w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${title}</title>
    <style>
      body{font-family:'Segoe UI',Tahoma,sans-serif;padding:24px;color:#000}
      .head{display:flex;align-items:center;gap:16px;border-bottom:2px solid #333;padding-bottom:12px}
      .head h2{margin:0 0 4px}
      .meta{color:#555;font-size:13px;margin:10px 0 14px}
      table{width:100%;border-collapse:collapse;font-size:13px}
      th,td{border:1px solid #999;padding:6px 8px;text-align:left}
      thead{background:#eef2f7}
      tfoot td{background:#f5f5f5;font-weight:700}
      @media print{body{padding:8mm}}
    </style></head><body>
      <div class="head">${logo}<div><h2>${title}</h2>
        <div>${stamp ? ("ตรา " + stamp.code + " · จอดฟรี " + stamp.free_hours + " ชม.") : "รวมทุกตราประทับ"}</div></div></div>
      <div class="meta">ช่วงรายงาน: <b>${d.period_label}</b> · ออกรายงานเมื่อ ${fmtDateTimeTH(d.generated_at)} · รวม ${g.count} คัน</div>
      <table>
        <thead><tr><th>#</th><th>ทะเบียน</th><th>เวลาเข้า</th><th>เวลาออก</th><th>เวลาจอด</th>
          <th>ค่าจอด</th><th>ส่วนลด</th><th>สุทธิ</th></tr></thead>
        <tbody>${rowsHtml || '<tr><td colspan="8" style="text-align:center;padding:20px">ไม่มีรายการ</td></tr>'}</tbody>
        <tfoot><tr>
          <td colspan="5" style="text-align:right">ยอดรวมการจอด ${g.count} คัน · เวลาจอดรวม ${_fmtDur(g.total_duration_min)}</td>
          <td style="text-align:right">${Math.round(g.total_fee).toLocaleString()}</td>
          <td style="text-align:right">${Math.round(g.total_discount).toLocaleString()}</td>
          <td style="text-align:right">${Math.round(g.total_net).toLocaleString()}</td>
        </tr></tfoot>
      </table>
      <script>window.onload=()=>setTimeout(()=>window.print(),400)<\/script>
    </body></html>`);
  w.document.close();
}

async function loadMonthlyReport() {
  _populateYearSelect();
  const year = document.getElementById("mr-year")?.value || new Date().getFullYear();
  try {
    const res = await api(`/api/cashier/monthly-report?year=${year}`);
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();

    // header summary
    document.getElementById("mr-total-fee").textContent =
      Math.round(data.grand_fee || 0).toLocaleString();
    document.getElementById("mr-total-count").textContent =
      (data.grand_count || 0).toLocaleString();
    document.getElementById("mr-total-in").textContent =
      (data.grand_in || 0).toLocaleString();
    document.getElementById("mr-total-out").textContent =
      (data.grand_out || 0).toLocaleString();
    document.getElementById("mr-generated").textContent =
      "ออกรายงานเมื่อ: " + fmtDateTimeTH(data.generated_at);

    // ตาราง
    const tbody = document.getElementById("monthly-body");
    const items = data.items || [];
    const genTime = fmtDateTimeTH(data.generated_at);
    tbody.innerHTML = items.map(it => `
      <tr>
        <td><b>${it.month_th}</b></td>
        <td>${(it.cars_in || 0).toLocaleString()}</td>
        <td>${(it.cars_out || 0).toLocaleString()}</td>
        <td>${(it.count || 0).toLocaleString()}</td>
        <td><b>${Math.round(it.total_fee || 0).toLocaleString()}</b></td>
        <td><span class="muted" style="font-family:monospace">${genTime}</span></td>
      </tr>`).join("") ||
      `<tr><td colspan="6" style="text-align:center;padding:30px;color:var(--text-dim)">ยังไม่มีข้อมูลในปีนี้</td></tr>`;

    drawMonthlyChart(items);
    loadYearlyReport();  // โหลดสรุปรายปีพร้อมกัน
  } catch (e) {
    toast("โหลดรายงานรายเดือนไม่สำเร็จ: " + e.message, "error");
  }
}

// รายงานยอดค่าจอดรายปี (item 3)
async function loadYearlyReport() {
  const years = document.getElementById("yr-years")?.value || 5;
  try {
    const res = await api(`/api/cashier/yearly-report?years=${years}`);
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    const tbody = document.getElementById("yearly-body");
    const items = (data.items || []).slice().reverse();  // ปีล่าสุดอยู่บน
    tbody.innerHTML = items.map(it => `
      <tr>
        <td><b>${it.year_th}</b> <span class="muted">(${it.year})</span></td>
        <td>${(it.cars_in || 0).toLocaleString()}</td>
        <td>${(it.cars_out || 0).toLocaleString()}</td>
        <td>${(it.count || 0).toLocaleString()}</td>
        <td><b>${Math.round(it.total_fee || 0).toLocaleString()}</b></td>
      </tr>`).join("") ||
      `<tr><td colspan="5" style="text-align:center;padding:30px;color:var(--text-dim)">ยังไม่มีข้อมูล</td></tr>`;
  } catch (e) {
    toast("โหลดรายงานรายปีไม่สำเร็จ: " + e.message, "error");
  }
}

function drawMonthlyChart(items) {
  const svg = document.getElementById("mr-chart");
  if (!svg) return;
  while (svg.firstChild) svg.removeChild(svg.firstChild);

  const wrap = svg.parentElement;
  const W = Math.max(wrap.clientWidth, 780);
  const H = 320;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("width", W);

  const padL = 60, padR = 60, padT = 20, padB = 50;
  const innerW = W - padL - padR;
  const innerH = H - padT - padB;
  const N = Math.max(1, items.length);
  const groupW = innerW / N;
  const barW = Math.max(6, Math.min(18, groupW / 4));

  const maxFee = Math.max(1, ...items.map(it => it.total_fee || 0));
  const maxCars = Math.max(1, ...items.map(it => Math.max(it.cars_in || 0, it.cars_out || 0)));

  const ns = "http://www.w3.org/2000/svg";
  const mk = (tag, attrs, text) => {
    const el = document.createElementNS(ns, tag);
    for (const k in attrs) el.setAttribute(k, attrs[k]);
    if (text != null) el.textContent = text;
    return el;
  };

  // grid lines + y-axis ticks (fee, ซ้าย)
  for (let i = 0; i <= 4; i++) {
    const y = padT + innerH - (innerH * i / 4);
    svg.appendChild(mk("line", {
      x1: padL, x2: padL + innerW, y1: y, y2: y,
      stroke: "#e3e8ef", "stroke-width": 1
    }));
    svg.appendChild(mk("text", {
      x: padL - 8, y: y + 4, "text-anchor": "end",
      "font-size": 11, fill: "#7a8294"
    }, Math.round(maxFee * i / 4).toLocaleString()));
    svg.appendChild(mk("text", {
      x: padL + innerW + 8, y: y + 4, "text-anchor": "start",
      "font-size": 11, fill: "#7a8294"
    }, Math.round(maxCars * i / 4).toLocaleString()));
  }
  // axis labels
  svg.appendChild(mk("text", {
    x: padL - 45, y: padT + innerH / 2, "text-anchor": "middle",
    transform: `rotate(-90 ${padL - 45} ${padT + innerH / 2})`,
    "font-size": 11, fill: "#2c8af0", "font-weight": 600
  }, "บาท"));
  svg.appendChild(mk("text", {
    x: padL + innerW + 42, y: padT + innerH / 2, "text-anchor": "middle",
    transform: `rotate(90 ${padL + innerW + 42} ${padT + innerH / 2})`,
    "font-size": 11, fill: "#27ae60", "font-weight": 600
  }, "คัน"));

  items.forEach((it, i) => {
    const gx = padL + groupW * i + groupW / 2;
    const fee = it.total_fee || 0;
    const ci = it.cars_in || 0;
    const co = it.cars_out || 0;
    const hFee = (fee / maxFee) * innerH;
    const hIn = (ci / maxCars) * innerH;
    const hOut = (co / maxCars) * innerH;

    // 3 bars side-by-side: fee, in, out
    svg.appendChild(mk("rect", {
      x: gx - barW * 1.6, y: padT + innerH - hFee, width: barW, height: hFee,
      fill: "#2c8af0", rx: 2
    }));
    svg.appendChild(mk("rect", {
      x: gx - barW * 0.5, y: padT + innerH - hIn, width: barW, height: hIn,
      fill: "#27ae60", rx: 2
    }));
    svg.appendChild(mk("rect", {
      x: gx + barW * 0.6, y: padT + innerH - hOut, width: barW, height: hOut,
      fill: "#e67e22", rx: 2
    }));

    // x-axis label (เดือน)
    const label = it.month_th ? it.month_th.split(" ")[0].substring(0, 3) : `${it.month}`;
    svg.appendChild(mk("text", {
      x: gx, y: padT + innerH + 18, "text-anchor": "middle",
      "font-size": 11, fill: "#3b4252"
    }, label));

    // tooltip-ish: fee number above
    if (fee > 0) {
      svg.appendChild(mk("text", {
        x: gx, y: padT + innerH - Math.max(hFee, hIn, hOut) - 6,
        "text-anchor": "middle", "font-size": 10, fill: "#2c8af0", "font-weight": 600
      }, Math.round(fee).toLocaleString()));
    }
  });

  // base axis
  svg.appendChild(mk("line", {
    x1: padL, x2: padL + innerW, y1: padT + innerH, y2: padT + innerH,
    stroke: "#9aa3b2", "stroke-width": 1.5
  }));
}

// ============================================================
// EXPORT TABLE → EXCEL (xlsx) + PRINT
// ใช้ได้กับทุกตารางที่มี id ใน admin
// ============================================================

function _collectTableData(tableEl, opts = {}) {
  // คืน { headers: [..], rows: [[..],..] } จาก <table>
  const skipLastCol = !!opts.skipLastCol;
  const headEls = Array.from(tableEl.querySelectorAll("thead th"));
  let endCol = headEls.length;
  if (skipLastCol) endCol = Math.max(0, endCol - 1);
  const headers = headEls.slice(0, endCol).map(th => (th.innerText || "").trim());

  const rows = [];
  tableEl.querySelectorAll("tbody tr").forEach(tr => {
    const cells = Array.from(tr.children).slice(0, endCol);
    // ข้ามแถว placeholder (colspan)
    if (cells.length === 1 && cells[0].colSpan > 1) return;
    rows.push(cells.map(td => (td.innerText || "").trim().replace(/\s+/g, " ")));
  });
  // opts.includeFoot: รวมแถวสรุป (tfoot) ลงในรายงานด้วย — กาง colspan ให้ตัวเลขตรงคอลัมน์
  if (opts.includeFoot) {
    tableEl.querySelectorAll("tfoot tr").forEach(tr => {
      const out = [];
      Array.from(tr.children).forEach(td => {
        out.push((td.innerText || "").trim().replace(/\s+/g, " "));
        for (let i = 1; i < (td.colSpan || 1); i++) out.push("");
      });
      rows.push(out.slice(0, endCol));
    });
  }
  return { headers, rows };
}

function exportTable(tableId, title, opts = {}) {
  const tbl = document.getElementById(tableId);
  if (!tbl) { toast("ไม่พบตาราง", "error"); return; }
  if (typeof XLSX === "undefined") { toast("SheetJS ยังไม่โหลด", "error"); return; }

  const { headers, rows } = _collectTableData(tbl, opts);
  if (rows.length === 0) { toast("ไม่มีข้อมูลให้ export", "warn"); return; }

  const ts = new Date();
  const stamp = `${ts.getFullYear()}${String(ts.getMonth() + 1).padStart(2, "0")}${String(ts.getDate()).padStart(2, "0")}_${String(ts.getHours()).padStart(2, "0")}${String(ts.getMinutes()).padStart(2, "0")}`;
  const reportRow = [`รายงาน: ${title}`];
  const dateRow = [`วันที่ออกรายงาน: ${ts.toLocaleString("th-TH")}`];
  const aoa = [reportRow, dateRow, [], headers, ...rows];

  const ws = XLSX.utils.aoa_to_sheet(aoa);
  // คำนวณ column width
  const colW = headers.map((h, i) => {
    const maxLen = Math.max(
      String(h).length,
      ...rows.map(r => String(r[i] ?? "").length)
    );
    return { wch: Math.min(40, Math.max(10, maxLen + 2)) };
  });
  ws["!cols"] = colW;
  ws["!merges"] = [
    { s: { r: 0, c: 0 }, e: { r: 0, c: Math.max(0, headers.length - 1) } },
    { s: { r: 1, c: 0 }, e: { r: 1, c: Math.max(0, headers.length - 1) } },
  ];

  const wb = XLSX.utils.book_new();
  const sheetName = title.replace(/[\\\/\*\?\[\]:]/g, "").substring(0, 31) || "Report";
  XLSX.utils.book_append_sheet(wb, ws, sheetName);
  XLSX.writeFile(wb, `${sheetName}_${stamp}.xlsx`);
  toast("Export Excel สำเร็จ", "success");
}

// นำเข้าสมาชิก + ทะเบียน จากไฟล์ Excel (ชีต members / plate_list) — upsert
async function importMembersExcel(input) {
  const file = input.files && input.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  toast("กำลังนำเข้าข้อมูล...", "info");
  try {
    // ไม่ตั้ง Content-Type เอง ให้ browser ใส่ multipart boundary ให้
    const res = await api("/api/settings/import", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));

    const m = data.members, p = data.plate_list;
    toast(
      `นำเข้าสำเร็จ — สมาชิก +${m.inserted}/แก้ ${m.updated} · ทะเบียน +${p.inserted}/แก้ ${p.updated}`,
      "success"
    );
    if (data.errors && data.errors.length) {
      console.warn("Import warnings:", data.errors);
    }
    if (typeof loadMembers === "function") loadMembers();
  } catch (e) {
    toast("Import ไม่สำเร็จ: " + e.message, "error");
  } finally {
    input.value = "";  // เคลียร์เพื่อให้เลือกไฟล์เดิมซ้ำได้
  }
}

function printTable(tableId, title, opts = {}) {
  const tbl = document.getElementById(tableId);
  if (!tbl) { toast("ไม่พบตาราง", "error"); return; }
  const { headers, rows } = _collectTableData(tbl, opts);
  if (rows.length === 0) { toast("ไม่มีข้อมูลให้พิมพ์", "warn"); return; }

  const win = window.open("", "_blank", "width=900,height=700");
  const stamp = new Date().toLocaleString("th-TH");
  const styles = `
    <style>
      body { font-family: 'Segoe UI', Tahoma, sans-serif; padding: 20px; color:#000; }
      h2 { margin:0 0 4px; }
      .meta { color:#555; font-size:12px; margin-bottom:14px; }
      table { width:100%; border-collapse:collapse; font-size:12px; }
      th, td { border:1px solid #888; padding:6px 8px; text-align:left; vertical-align:top; }
      thead { background:#e9eef5; }
      tfoot td { background:#f5f5f5; font-weight:600; }
      @media print { body { padding:8mm; } }
    </style>`;
  const thead = `<tr>${headers.map(h => `<th>${h}</th>`).join("")}</tr>`;
  const body = rows.map(r =>
    `<tr>${r.map(c => `<td>${(c || "").replace(/&/g, "&amp;").replace(/</g, "&lt;")}</td>`).join("")}</tr>`
  ).join("");

  win.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${title}</title>${styles}</head>
    <body>
      <h2>${title}</h2>
      <div class="meta">ออกรายงานเมื่อ: ${stamp} · จำนวน ${rows.length} รายการ</div>
      <table><thead>${thead}</thead><tbody>${body}</tbody></table>
      <script>window.onload=()=>{setTimeout(()=>{window.print();},300)}<\/script>
    </body></html>`);
  win.document.close();
}

// =================================================================
// Keycard มอเตอร์ไซค์ (booth) — popup ให้แคชเชียร์กรอก เข้า/ออก
// เครื่องอ่านตัวเดียวใช้ทั้งเข้า-ออก -> ต้องเลือกทิศเอง (ระบบเดาให้สลับจากครั้งก่อน)
// =================================================================
let _kcDir = "in";

function setKcDir(dir) {
  _kcDir = dir;
  const bIn = document.getElementById("kc-dir-in");
  const bOut = document.getElementById("kc-dir-out");
  if (bIn) bIn.className = "btn btn-sm " + (dir === "in" ? "btn-primary" : "btn-secondary");
  if (bOut) bOut.className = "btn btn-sm " + (dir === "out" ? "btn-primary" : "btn-secondary");
}
function getKcDir() { return _kcDir; }

async function openKeycardModal(cardNo) {
  cardNo = (cardNo || "").trim();
  if (!cardNo) { toast("ยังไม่มีเลขบัตร — แตะบัตรก่อน", "error"); return; }
  document.getElementById("kc-card").value = cardNo;
  document.getElementById("kc-plate").value = "";
  document.getElementById("kc-contact").value = "";
  setKcDir("in");
  const info = document.getElementById("kc-member-info");
  if (info) info.textContent = "กำลังตรวจบัตร…";
  document.getElementById("mc-keycard-modal").classList.add("open");
  // เติมล่วงหน้า: เดาทิศ + ถ้าผูกสมาชิกดึงทะเบียน/ชื่อมาเติม
  try {
    const d = await api("/api/cameras/mc-keycard/info?card_no=" + encodeURIComponent(cardNo)).then(r => r.json());
    if (d.suggested_direction) setKcDir(d.suggested_direction);
    if (d.plates && d.plates.length) document.getElementById("kc-plate").value = d.plates[0];
    if (d.member_name) document.getElementById("kc-contact").value = d.member_name;
    if (info) {
      info.textContent = d.member_name
        ? `สมาชิก: ${d.member_name}` + (d.last_direction ? ` · ครั้งก่อน: ${d.last_direction === "in" ? "เข้า" : "ออก"}` : "")
        : "บัตรนี้ไม่ผูกสมาชิก (ผู้มาติดต่อ)";
    }
  } catch (e) { if (info) info.textContent = ""; }
}

function closeKeycardModal() {
  document.getElementById("mc-keycard-modal").classList.remove("open");
  const disp = document.getElementById("mc-keycard-display");
  if (disp) disp.value = "";
}

async function submitKeycard() {
  const card = document.getElementById("kc-card").value.trim();
  const direction = getKcDir();
  const plate = document.getElementById("kc-plate").value.trim();
  const contact = document.getElementById("kc-contact").value.trim();
  if (!card) { toast("ไม่มีเลขบัตร", "error"); return; }
  if (direction !== "in" && direction !== "out") { toast("เลือกขาเข้า/ขาออก", "error"); return; }
  try {
    const res = await api("/api/cameras/mc-keycard", {
      method: "POST",
      body: JSON.stringify({ card_no: card, direction, license_plate: plate, contact }),
    });
    const d = await res.json();
    if (!d.ok) { toast(d.detail || "บันทึกไม่สำเร็จ", "error"); return; }
    closeKeycardModal();
    if (direction === "out") {
      // ขาออก -> เปิดจอคิดเงิน (Exit Modal) ด้วย event ที่เพิ่งบันทึก
      presentExitModal({ id: d.event_id, camera_key: d.camera_key, camera_name: d.camera_name,
                      license_plate: d.plate });
    } else {
      toast(`ขาเข้า ${plate || card} — เปิดไม้กั้น ✓`, "success");
    }
  } catch (e) { toast("บันทึกล้มเหลว: " + e.message, "error"); }
}

// กรอกทะเบียน Manual โดย รปภ. (กล่องเขียว=เข้า / แดง=ออก)
//  - ขาเข้า: บันทึก + เปิดไม้กั้นเลย (ไม่เด้ง modal)
//  - ขาออก: บันทึก แล้วเปิด "จอคิดเงิน" (Exit Modal) ให้คิดค่าจอด+เปิดไม้กั้น
async function manualEntry(direction, openGate) {
  const el = document.getElementById(direction === "in" ? "manual-in-plate" : "manual-out-plate");
  const plate = (el.value || "").trim();
  if (!plate) { toast("กรอกทะเบียนก่อน", "error"); el.focus(); return; }
  // ขาออกต้องคิดเงิน -> ยังไม่เปิดไม้กั้นตรงนี้ (เปิดหลังเก็บเงินใน Exit Modal)
  const open_gate = direction === "out" ? false : openGate;
  try {
    const res = await api("/api/cameras/manual-entry", {
      method: "POST",
      body: JSON.stringify({ license_plate: plate, direction, open_gate }),
    });
    const d = await res.json();
    if (!d.ok) { toast(d.detail || "บันทึกไม่สำเร็จ", "error"); return; }
    el.value = "";
    if (direction === "out") {
      // เปิดจอคิดเงินด้วย event ที่เพิ่งบันทึก (คำนวณค่าจอดจากเวลาเข้า + เก็บเงิน + เปิดไม้กั้น)
      presentExitModal({ id: d.event_id, camera_key: d.camera_key, camera_name: d.camera_name,
                      license_plate: d.plate });
    } else {
      toast(openGate ? `ขาเข้า ${plate} — เปิดไม้กั้น ✓` : `บันทึกขาเข้า ${plate} ✓`, "success");
    }
  } catch (e) { toast("บันทึกล้มเหลว: " + e.message, "error"); }
}

// =================================================================
// Card reader (ZKTeco CR20E) — keyboard-wedge
// -----------------------------------------------------------------
// CR20E ต่อ USB ที่เครื่อง kiosk แล้วทำตัวเป็นคีย์บอร์ด: พอแตะบัตรจะ "พิมพ์"
// เลขบัตรรัว ๆ แล้วจบด้วย Enter เราดักจังหวะพิมพ์ที่เร็วผิดมนุษย์ -> ถือเป็นการแตะบัตร
// แล้วเด้ง popup keycard ให้แคชเชียร์กรอก เข้า/ออก (booth มอเตอร์ไซค์)
//
// ตั้งค่า (ผ่าน console ครั้งเดียวต่อเครื่อง):
//   cardWedge.setCam('mc_entry')   // หรือ 'mc_exit' — เลนของ kiosk เครื่องนี้
//   cardWedge.disable() / cardWedge.enable()
// =================================================================
const cardWedge = (function () {
  const MIN_LEN = 4;        // ความยาวเลขบัตรขั้นต่ำ
  const MAX_GAP = 70;       // ms ระหว่างคีย์ — เกินนี้ถือว่า "พิมพ์มือ" ไม่ใช่บัตร
  let buf = "", lastT = 0, busy = false;

  const targetCam = () => localStorage.getItem("CARD_TRIGGER_CAM") || "mc_entry";
  const isEnabled = () => localStorage.getItem("CARD_TRIGGER_ENABLED") !== "0";

  function submit(cardNo) {
    // booth มอเตอร์ไซค์: แตะบัตร -> โชว์ในช่อง Keycard + เด้ง popup ให้แคชเชียร์กรอก
    const disp = document.getElementById("mc-keycard-display");
    if (disp) disp.value = cardNo;
    if (typeof openKeycardModal === "function") openKeycardModal(cardNo);
  }

  document.addEventListener("keydown", (e) => {
    if (!isEnabled()) return;
    // กำลังพิมพ์ในช่องกรอก "แบบแก้ไขได้" -> ปล่อยให้พิมพ์ปกติ (ช่อง readonly ไม่บล็อก)
    const el = document.activeElement;
    if (el && (el.matches("input:not([readonly]):not([disabled]), textarea") || el.isContentEditable)) return;

    const now = Date.now();
    if (e.key === "Enter") {
      if (buf.length >= MIN_LEN) { e.preventDefault(); submit(buf); }
      buf = "";
      return;
    }
    if (e.key.length === 1) {
      if (now - lastT > MAX_GAP) buf = "";   // ช้าเกิน = เริ่มชุดใหม่ (กรองการพิมพ์มือ)
      buf += e.key;
      lastT = now;
    }
  });

  return {
    setCam: (k) => { localStorage.setItem("CARD_TRIGGER_CAM", k); toast("ตั้งกล้องแตะบัตร: " + k, "info"); },
    enable: () => { localStorage.setItem("CARD_TRIGGER_ENABLED", "1"); toast("เปิดเครื่องอ่านบัตร", "info"); },
    disable: () => { localStorage.setItem("CARD_TRIGGER_ENABLED", "0"); toast("ปิดเครื่องอ่านบัตร", "info"); },
    status: () => ({ enabled: isEnabled(), camera: targetCam() }),
  };
})();
window.cardWedge = cardWedge;

// ---------- start ----------
bootstrap();
