// =================================================================
// Settings page
// =================================================================

function getToken() { return localStorage.getItem("token"); }
function api(path, options = {}) {
  const opts = { ...options, headers: { ...(options.headers || {}) } };
  const token = getToken();
  if (token) opts.headers["Authorization"] = "Bearer " + token;
  // FormData ต้องให้ browser ใส่ multipart boundary เอง — ห้ามตั้ง Content-Type
  if (options.body && !(options.body instanceof FormData) && !opts.headers["Content-Type"]) {
    opts.headers["Content-Type"] = "application/json";
  }
  return fetch(path, opts).then(res => {
    if (res.status === 401) {
      localStorage.clear();
      location.href = "/login";
      throw new Error("unauthorized");
    }
    return res;
  });
}

function logout() { localStorage.clear(); location.href = "/login"; }

// ===== Export ทุกตารางเป็นไฟล์ Excel =====
// ต้องดึงผ่าน fetch (แนบ Bearer token) แล้วแปลงเป็น blob — ลิงก์ <a> ตรง ๆ ไม่แนบ token
async function exportAllTables() {
  toast("กำลังสร้างไฟล์ Excel...", "info");
  try {
    const res = await api("/api/settings/export");
    if (!res.ok) throw new Error("HTTP " + res.status);
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") || "";
    const m = cd.match(/filename="?([^"]+)"?/);
    const fname = m ? m[1] : "anpr_export.xlsx";
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    toast("ดาวน์โหลดไฟล์ " + fname + " สำเร็จ", "success");
  } catch (e) {
    toast("Export ไม่สำเร็จ: " + e.message, "error");
  }
}

// ===== Backup / Restore ฐานข้อมูล (ข้อ 11) =====
async function backupDatabase() {
  toast("กำลังสร้างไฟล์สำรอง...", "info");
  try {
    const res = await api("/api/settings/backup");
    if (!res.ok) throw new Error("HTTP " + res.status);
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") || "";
    const m = cd.match(/filename="?([^"]+)"?/);
    const fname = m ? m[1] : "anpr_backup.db";
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = fname;
    document.body.appendChild(a); a.click(); a.remove();
    URL.revokeObjectURL(url);
    toast("ดาวน์โหลด backup สำเร็จ", "success");
  } catch (e) { toast("Backup ไม่สำเร็จ: " + e.message, "error"); }
}

async function restoreDatabase() {
  const input = document.getElementById("restore-file");
  const file = input.files && input.files[0];
  if (!file) { toast("เลือกไฟล์ .db ก่อน", "error"); return; }
  if (!confirm("⚠ การกู้คืนจะเขียนทับฐานข้อมูลปัจจุบันทั้งหมด!\nระบบจะสำรองของเดิมให้ก่อน — ยืนยันดำเนินการ?")) return;

  const fd = new FormData();
  fd.append("file", file);
  toast("กำลังกู้คืนฐานข้อมูล...", "info");
  const box = document.getElementById("restore-result");
  try {
    const res = await api("/api/settings/restore", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
    box.innerHTML = `<div style="background:var(--bg-2);border:1px solid var(--success);border-radius:8px;padding:12px;font-size:13px">
      ✅ กู้คืนสำเร็จ — สำรองของเดิมไว้เป็น <b>${data.backup_saved}</b><br>
      <span style="color:var(--warn)">⚠ กรุณารีสตาร์ท server เดี๋ยวนี้ เพื่อให้ข้อมูลใหม่มีผล</span>
    </div>`;
    toast("กู้คืนสำเร็จ — รีสตาร์ท server ด้วย", "success");
    input.value = "";
  } catch (e) { toast("กู้คืนไม่สำเร็จ: " + e.message, "error"); }
}

// ===== Import members + plate_list จากไฟล์ Excel =====
async function importTables() {
  const input = document.getElementById("import-file");
  const file = input.files && input.files[0];
  if (!file) { toast("เลือกไฟล์ .xlsx ก่อน", "error"); return; }

  const fd = new FormData();
  fd.append("file", file);
  toast("กำลังนำเข้าข้อมูล...", "info");
  const box = document.getElementById("import-result");
  box.innerHTML = "";
  try {
    // ไม่ตั้ง Content-Type เอง ให้ browser ใส่ multipart boundary ให้
    const res = await api("/api/settings/import", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));

    const m = data.members, p = data.plate_list;
    let html = `<div style="background:var(--bg-2);border:1px solid var(--border-soft);border-radius:8px;padding:12px;font-size:13px">
      <div>👤 สมาชิก: เพิ่ม <b>${m.inserted}</b> · อัปเดต <b>${m.updated}</b> · ข้าม <b>${m.skipped}</b></div>
      <div>🚗 ทะเบียน: เพิ่ม <b>${p.inserted}</b> · อัปเดต <b>${p.updated}</b> · ข้าม <b>${p.skipped}</b></div>`;
    if (data.errors && data.errors.length) {
      html += `<div style="margin-top:8px;color:var(--warn)">⚠ ข้อสังเกต ${data.errors.length} รายการ:</div>
        <ul style="margin:4px 0 0 18px;color:var(--text-dim)">` +
        data.errors.map(e => `<li>${e}</li>`).join("") + `</ul>`;
    }
    html += `</div>`;
    box.innerHTML = html;
    toast("นำเข้าข้อมูลสำเร็จ", "success");
    input.value = "";
    if (typeof loadUsers === "function") { /* refresh ถ้ามีตารางที่เกี่ยว */ }
  } catch (e) {
    toast("Import ไม่สำเร็จ: " + e.message, "error");
  }
}

function toast(msg, type = "info") {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = "toast " + type + " show";
  setTimeout(() => { t.className = "toast"; }, 3000);
}

async function bootstrap() {
  if (!getToken()) { location.href = "/login"; return; }
  try {
    const me = await api("/api/auth/me").then(r => r.json());
    document.getElementById("user-name").textContent =
      (me.full_name || me.username) + ` (${me.role})`;
    if (me.role !== "admin") {
      toast("เฉพาะ admin เท่านั้นที่เข้าหน้านี้ได้", "error");
      setTimeout(() => location.href = "/", 1500);
      return;
    }
    await loadDeviceSettings();   // ต้องมาก่อน loadCameras/loadServerAddress (ใช้สร้าง push URL)
    await loadServerAddress();
    loadCameras();
    loadPushDiagnostics();        // ตรวจว่า event จากกล้องเข้ามาถึง server หรือยัง
    loadUsers();
    loadCapacity();
    loadAnprConfig();
    if (deviceCaps.has_led) loadLedConfig();
  } catch (e) { console.error(e); }
}

// ---------- ชุดอุปกรณ์ / ยี่ห้อกล้อง (Dahua / Excelsoo / Hikvision) ----------
// ค่าเดียวคุมทั้งระบบ — ไม้กั้น/IPC ล็อคตามยี่ห้อที่เลือก (เปิด-ปิดแยกได้)
// ดูดความสามารถ/คำอธิบายทั้งหมดจาก server (app/services/camera_vendor.py) เพื่อไม่ให้
// ข้อความยี่ห้อกระจายอยู่ทั้ง JS และ Python
let deviceCaps = {
  vendor: "", label: "—", model: "", protocol: "",
  barrier_method: "", trust_list_method: "",
  has_led: false, can_pull_snapshot: true, camera_opens_itself: true,
  push_url_suffix: "", push_url_per_camera: false, setup_steps: [],
  barrier_enabled: true, trust_list_enabled: true, options: [],
};

async function loadDeviceSettings() {
  try {
    deviceCaps = await api("/api/settings/device").then(r => r.json());
  } catch (e) { console.error("loadDeviceSettings", e); return; }

  const selVendor = document.getElementById("dev-vendor");
  selVendor.innerHTML = (deviceCaps.options || []).map(o =>
    `<option value="${o.value}" ${o.value === deviceCaps.vendor ? "selected" : ""}>${o.label}</option>`
  ).join("");
  document.getElementById("dev-barrier").value = deviceCaps.barrier_enabled ? "1" : "0";
  document.getElementById("dev-trust").value = deviceCaps.trust_list_enabled ? "1" : "0";
  renderDeviceSummary();
  applyDeviceVisibility();
}

function renderDeviceSummary() {
  const box = document.getElementById("dev-summary");
  if (!box) return;
  const bar = deviceCaps.barrier_enabled ? "✅ เปิด" : "⛔ ปิด";
  const tr = deviceCaps.trust_list_enabled ? "✅ เปิด" : "⛔ ปิด";
  box.innerHTML = `
    <div>📡 <b>ตรวจจับ:</b> ${deviceCaps.label} — ${deviceCaps.protocol}</div>
    <div>🚧 <b>ไม้กั้น (${bar}):</b> ${deviceCaps.barrier_method}</div>
    <div>📥 <b>นำทะเบียนขึ้น IPC (${tr}):</b> ${deviceCaps.trust_list_method}</div>
    <div class="muted" style="margin-top:6px;font-size:12px">
      ${deviceCaps.can_pull_snapshot
        ? "ยี่ห้อนี้ดึงภาพสดจากกล้องได้ (ปุ่มภาพสด/แตะบัตรได้ภาพทันที)"
        : "ยี่ห้อนี้เป็น push-only — ภาพสดมาจากเฟรมที่กล้อง push มา หรือตั้ง RTSP ไว้"}
      ${deviceCaps.has_led ? " · มีป้าย LED ในตัวกล้อง (ตั้งข้อความได้ด้านล่าง)" : ""}
    </div>`;
}

function applyDeviceVisibility() {
  // ซ่อนส่วนที่ยี่ห้อที่เลือกทำไม่ได้ — เพื่อไม่ให้ admin ตั้งค่าสิ่งที่ไม่มีจริง
  const led = document.getElementById("led-section");
  if (led) led.style.display = deviceCaps.has_led ? "" : "none";
}

async function saveDeviceSettings() {
  const payload = {
    vendor: document.getElementById("dev-vendor").value,
    barrier_enabled: document.getElementById("dev-barrier").value === "1",
    trust_list_enabled: document.getElementById("dev-trust").value === "1",
  };
  const btn = document.getElementById("dev-save-btn");
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ กำลังบันทึก…";
  try {
    const res = await api("/api/settings/device", { method: "PUT", body: JSON.stringify(payload) });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(d.detail || ("HTTP " + res.status));
    deviceCaps = d;
    renderDeviceSummary();
    applyDeviceVisibility();
    updateServerPreview();
    loadCameras();          // push URL/คำแนะนำเปลี่ยนตามยี่ห้อ
    if (deviceCaps.has_led) loadLedConfig();
    toast("บันทึกชุดอุปกรณ์แล้ว — มีผลทันที ไม่ต้องรีสตาร์ท", "success");
  } catch (e) {
    toast("บันทึกไม่สำเร็จ: " + e.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

// ---------- ANPR confidence threshold ----------
async function loadAnprConfig() {
  try {
    const c = await api("/api/settings/anpr").then(r => r.json());
    document.getElementById("anpr-threshold").value = c.low_confidence_threshold ?? 80;
    document.getElementById("anpr-dup-seconds").value = c.dup_filter_seconds ?? 30;
  } catch (e) { console.error(e); }
}

async function saveAnprConfig() {
  let v = parseInt(document.getElementById("anpr-threshold").value, 10);
  if (isNaN(v)) v = 80;
  v = Math.max(0, Math.min(100, v));
  document.getElementById("anpr-threshold").value = v;

  let dup = parseInt(document.getElementById("anpr-dup-seconds").value, 10);
  if (isNaN(dup)) dup = 30;
  dup = Math.max(0, Math.min(3600, dup));
  document.getElementById("anpr-dup-seconds").value = dup;

  try {
    const res = await api("/api/settings/anpr", {
      method: "PUT",
      body: JSON.stringify({ low_confidence_threshold: v, dup_filter_seconds: dup }),
    });
    if (!res.ok) throw new Error("save failed");
    toast("บันทึกการตั้งค่า ANPR แล้ว", "success");
  } catch (e) { toast("บันทึกไม่สำเร็จ", "error"); }
}

// ---------- ตรวจสอบการรับ event จากกล้อง (Push) ----------
// ตอบคำถาม "ทำไมรถวิ่งแล้วไม่มีทะเบียน": ดูว่า push เข้ามาถึง server หรือยัง,
// ถูกปฏิเสธเพราะยี่ห้อไม่ตรงหรือไม่, และ URL ที่ต้องตั้งในกล้องคืออะไร
async function loadPushDiagnostics(manual = false) {
  const box = document.getElementById("push-diag-result");
  const hintEl = document.getElementById("push-diag-hint");
  const btn = document.getElementById("push-diag-btn");
  if (!box) return;
  if (manual && btn) { btn.disabled = true; btn.textContent = "⏳ กำลังตรวจ…"; }
  try {
    const d = await api("/api/cameras/push-diagnostics").then(r => r.json());
    const ago = (s) => {
      if (s === null || s === undefined) return '<span style="color:#c0392b">ยังไม่เคยได้รับ</span>';
      if (s < 60) return `${Math.round(s)} วินาทีที่แล้ว`;
      if (s < 3600) return `${Math.round(s / 60)} นาทีที่แล้ว`;
      return `${(s / 3600).toFixed(1)} ชั่วโมงที่แล้ว`;
    };
    const rows = (d.cameras || []).map(c => `
      <tr>
        <td><b>${c.key}</b><br><span class="muted" style="font-size:11px">${c.name}</span></td>
        <td>${c.ip}</td>
        <td style="font-family:monospace;font-size:11px;word-break:break-all">${c.push_url}</td>
        <td>${ago(c.seconds_since_last_push)}<br>
            <span class="muted" style="font-size:11px">${c.push_count ? `${c.push_count} ครั้ง` : "—"}${
              c.rejected ? ` · <span style="color:#c0392b">ถูกปฏิเสธ ${c.rejected}</span>` : ""}</span></td>
        <td>${c.last_plate
              ? `<b>${c.last_plate}</b><br><span class="muted" style="font-size:11px">${c.last_plate_at || ""}</span>`
              : "—"}</td>
      </tr>`).join("");
    const bad = d.rejected_recent > 0
      || !(d.cameras || []).some(c => c.push_count > 0 || c.last_push_at);
    const portWarn = (d.runtime_port && d.stored_server_port && d.runtime_port !== d.stored_server_port)
      ? `<div style="color:#c0392b">พอร์ตที่บันทึกไว้ ${d.stored_server_port} ไม่ตรงกับที่รันจริง ${d.runtime_port}</div>`
      : "";
    // เตือนเพิ่มถ้าเปิดเว็บผ่าน localhost — URL ที่การ์ดกล้องโชว์จะใช้ IP ในวง LAN ให้แล้ว
    const localWarn = (location.hostname === "localhost" || location.hostname === "127.0.0.1")
      ? `<div class="muted" style="font-size:12px">คุณเปิดหน้านี้ผ่าน localhost — Push URL
         ที่แสดงใช้ IP ในวง LAN (${d.lan_ip}) เพื่อให้กล้องเรียกได้</div>`
      : "";
    const others = Object.entries(d.other_sources || {});
    const otherHtml = others.length ? `
      <div class="muted" style="font-size:12px;margin-top:8px">
        มี request จาก IP ที่ไม่ตรงกับกล้องในระบบ:
        ${others.map(([ip, st]) => `${ip} (${st.count} ครั้ง${st.rejected ? `, ถูกปฏิเสธ ${st.rejected}` : ""})`).join(" · ")}
      </div>` : "";
    box.innerHTML = `
      <div style="font-size:13px;margin-bottom:10px;line-height:1.7">
        <div>🧩 ยี่ห้อที่เลือก: <b>${d.vendor_label}</b> <span class="muted">(${d.vendor})</span></div>
        <div>🌐 Push target: <code>${d.base_url}</code></div>
        ${portWarn}
        ${localWarn}
        <div style="margin-top:8px;padding:8px 10px;border-radius:6px;
             background:${bad ? "rgba(192,57,43,.12)" : "rgba(22,163,74,.12)"}">${d.hint}</div>
        ${otherHtml}
      </div>
      <table class="history-table">
        <thead><tr>
          <th>กล้อง</th><th>IP</th><th>Push URL ที่ต้องตั้งในกล้อง</th>
          <th>push ล่าสุด</th><th>ทะเบียนล่าสุด</th>
        </tr></thead>
        <tbody>${rows || '<tr><td colspan="5" style="text-align:center">ไม่มีกล้อง</td></tr>'}</tbody>
      </table>`;
    if (hintEl) hintEl.textContent = manual
      ? "อัปเดตล่าสุด: " + new Date().toLocaleTimeString("th-TH") : "";
  } catch (e) {
    box.innerHTML = `<div style="color:#c0392b">ตรวจสอบไม่สำเร็จ: ${e.message}</div>`;
  } finally {
    if (manual && btn) { btn.disabled = false; btn.textContent = "🔍 ตรวจสอบตอนนี้"; }
  }
}

// ---------- LED sign (ป้ายทะเบียนในตัวกล้อง) ----------
// กล้องรองรับจริงแค่ 3 state (sid) เท่านั้น — ยุบ config ให้ตรงกับ hardware แล้วแยกแต่ละ state
// ตามทิศทาง (เข้า/ออก) อีกชั้น เพราะจอเข้ากับจอออกเป็นคนละตัวกัน พูดข้อความคนละแบบได้ (ดูเหตุผล
// เต็มใน hikvision_led.py::SCENE_TO_SID)
const LED_SCENES = [
  { key: "registered_in",  label: "Registered Vehicle Passing Mode — ขาเข้า",
    hint: "รถที่ระบบรู้จักแล้ว (VIP / Member) เข้า → sid 3 ของกล้องขาเข้า" },
  { key: "registered_out", label: "Registered Vehicle Passing Mode — ขาออก",
    hint: "รถที่ระบบรู้จักแล้ว (VIP / Member) ออกฟรี → sid 3 ของกล้องขาออก" },
  { key: "temporary_in",   label: "Temporary Vehicle Passing Mode — ขาเข้า",
    hint: "รถที่ไม่รู้จัก / ผู้มาติดต่อ / ถูกระงับสิทธิ์ เข้า → sid 1 ของกล้องขาเข้า" },
  { key: "temporary_out",  label: "Temporary Vehicle Passing Mode — ขาออก",
    hint: "รถที่จ่ายค่าจอดแล้วออก (ใช้ {fee}/{duration} ได้) → sid 1 ของกล้องขาออก" },
  { key: "idle_in",        label: "Idle Mode — ขาเข้า",
    hint: "ไม่มีรถที่จอขาเข้า → sid 2 — ไม่มี event ให้ยิง ระบบจะส่งให้ทันทีตอนกดบันทึกด้านล่าง" },
  { key: "idle_out",       label: "Idle Mode — ขาออก",
    hint: "ไม่มีรถที่จอขาออก → sid 2 — ไม่มี event ให้ยิง ระบบจะส่งให้ทันทีตอนกดบันทึกด้านล่าง" },
];

async function loadLedConfig() {
  try {
    const cfg = await api("/api/settings/led").then(r => r.json());
    document.getElementById("led-enabled").checked = !!cfg.enabled;
    document.getElementById("led-scenes").innerHTML = LED_SCENES.map(s => {
      const rule = (cfg.scenes || {})[s.key] || {};
      return `
      <div class="settings-card" style="margin-bottom:10px;padding:14px" data-scene="${s.key}">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
          <b>${s.label}</b>
          <label style="display:flex;align-items:center;gap:6px;font-size:13px">
            <input type="checkbox" class="led-scene-enabled" ${rule.enabled !== false ? "checked" : ""} style="width:auto" />
            เปิดใช้
          </label>
        </div>
        <div class="muted" style="font-size:12px;margin-bottom:8px">${s.hint}</div>
        <div class="form-grid">
          <label>บรรทัดบน (≤ 40 ตัวอักษร)</label>
          <input type="text" class="led-scene-text" value="${(rule.text || "").replace(/"/g, "&quot;")}" maxlength="40" />
          <label>บรรทัดล่าง (ว่าง = คงวันที่-เวลาเดิม)</label>
          <input type="text" class="led-scene-text2" value="${(rule.text2 || "").replace(/"/g, "&quot;")}" maxlength="40" placeholder="ปล่อยว่างไว้ถ้าไม่อยากเปลี่ยน" />
        </div>
      </div>`;
    }).join("");
  } catch (e) { console.error(e); }

  // เติม dropdown กล้องสำหรับปุ่มทดสอบ (ใช้ config เดียวกับ loadCameras)
  try {
    const cams = await api("/api/cameras/config").then(r => r.json());
    const sel = document.getElementById("led-test-camera");
    if (sel) {
      sel.innerHTML = cams.map(c => `<option value="${c.key}">${c.name} (${c.key})</option>`).join("");
    }
  } catch (e) { console.error(e); }
}

async function saveLedConfig() {
  const scenes = {};
  document.querySelectorAll("#led-scenes [data-scene]").forEach(card => {
    const key = card.dataset.scene;
    scenes[key] = {
      enabled: card.querySelector(".led-scene-enabled").checked,
      text: card.querySelector(".led-scene-text").value,
      text2: card.querySelector(".led-scene-text2").value,
    };
  });
  const payload = { enabled: document.getElementById("led-enabled").checked, scenes };
  try {
    const res = await api("/api/settings/led", { method: "PUT", body: JSON.stringify(payload) });
    if (!res.ok) throw new Error("save failed");
    toast("บันทึกป้าย LED สำเร็จ — ข้อความ Idle กำลังส่งไปทุกกล้อง", "success");
  } catch (e) { toast("บันทึกไม่สำเร็จ: " + e.message, "error"); }
}

async function testLedMessage() {
  const key = document.getElementById("led-test-camera").value;
  const sid = parseInt(document.getElementById("led-test-sid").value, 10) || 1;
  const message = document.getElementById("led-test-message").value.trim() || "ทดสอบระบบ LED";
  const message2 = document.getElementById("led-test-message2").value.trim();
  const resultEl = document.getElementById("led-test-result");
  if (!key) { toast("ไม่มีกล้องให้ทดสอบ", "error"); return; }
  resultEl.style.display = "block";
  resultEl.textContent = "⏳ กำลังส่ง...";
  try {
    const res = await api(`/api/cameras/${key}/led/test`, {
      method: "POST",
      body: JSON.stringify({ message, message2, sid }),
    });
    const d = await res.json();
    resultEl.textContent = JSON.stringify(d, null, 2);
    toast(d.ok ? "ส่งสำเร็จ ✅ (เช็คป้ายจริงว่าขึ้นไหม)" : "กล้องตอบ error — ดูรายละเอียดด้านล่าง", d.ok ? "success" : "error");
  } catch (e) {
    resultEl.textContent = "❌ " + e.message;
    toast("ส่งไม่สำเร็จ: " + e.message, "error");
  }
}

// ---------- Server address (push target) ----------
let serverAddr = { server_ip: "", server_port: 8000 };

async function loadServerAddress() {
  try {
    serverAddr = await api("/api/settings/server-address").then(r => r.json());
    document.getElementById("srv-ip").value = serverAddr.server_ip || "";
    document.getElementById("srv-port").value = serverAddr.server_port || 8000;
  } catch (e) { console.error(e); }
  // live preview เมื่อพิมพ์ + แสดงสถานะเริ่มต้น
  document.getElementById("srv-ip").addEventListener("input", updateServerPreview);
  document.getElementById("srv-port").addEventListener("input", updateServerPreview);
  updateServerPreview();
  if (serverAddr.server_ip) {
    setServerStatus(`✅ ใช้งานอยู่: ${serverAddr.server_ip}:${serverAddr.server_port}`, "var(--ok, #16a34a)");
  } else {
    setServerStatus("⚠️ ยังไม่ได้ตั้งค่า — ใช้ที่อยู่ของเบราว์เซอร์ชั่วคราว", "#b45309");
  }
}

function updateServerPreview() {
  const ip = document.getElementById("srv-ip").value.trim();
  const port = parseInt(document.getElementById("srv-port").value, 10) || 8000;
  const base = ip ? `http://${ip}:${port}` : location.origin;
  const suffix = deviceCaps.push_url_per_camera
    ? `${deviceCaps.push_url_suffix}<camera_key>`
    : deviceCaps.push_url_suffix;
  document.getElementById("srv-preview").textContent =
    `${base}${suffix || ""}  (${deviceCaps.label} — ${deviceCaps.protocol})`;
}

function setServerStatus(msg, color) {
  const el = document.getElementById("srv-status");
  el.textContent = msg;
  el.style.color = color || "";
}

async function saveServerAddress() {
  const btn = document.getElementById("srv-save-btn");
  const payload = {
    server_ip: document.getElementById("srv-ip").value.trim(),
    server_port: parseInt(document.getElementById("srv-port").value, 10) || 8000,
  };
  if (!payload.server_ip) { toast("กรุณากรอก Server IP", "error"); return; }

  btn.disabled = true;
  const orig = btn.textContent;
  btn.textContent = "กำลังบันทึก...";
  setServerStatus("กำลังบันทึก...", "");
  try {
    const res = await api("/api/settings/server-address", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "บันทึกไม่สำเร็จ");
    }
    serverAddr = payload;
    toast("บันทึกที่อยู่ Server สำเร็จ", "success");
    const now = new Date().toLocaleTimeString("th-TH");
    setServerStatus(`✅ บันทึกแล้ว ${now} — ${payload.server_ip}:${payload.server_port}`, "var(--ok, #16a34a)");
    loadCameras();  // refresh push URLs
  } catch (e) {
    toast(e.message, "error");
    setServerStatus(`❌ ${e.message}`, "var(--err, #dc2626)");
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

// ที่อยู่ฐานของ Push URL — ใช้ค่าที่ตั้งไว้ ถ้ายังไม่ตั้งใช้ origin ปัจจุบันเป็น fallback
// ถ้าเปิดเว็บผ่าน localhost/127.0.0.1 ต้องใช้ IP ในวง LAN แทน (กล้องใช้ 127.0.0.1 ไม่ได้)
function pushBaseUrl() {
  const port = serverAddr.server_port || 8000;
  if (serverAddr.server_ip) {
    return `http://${serverAddr.server_ip}:${port}`;
  }
  const host = location.hostname;
  if (host === "localhost" || host === "127.0.0.1" || host === "::1") {
    const lan = deviceCaps.lan_ip;
    if (lan) return `http://${lan}:${port}`;
  }
  return location.origin;
}

// ---------- Parking capacity ----------
async function loadCapacity() {
  try {
    const c = await api("/api/parking/capacity").then(r => r.json());
    document.getElementById("cap-car").value = c.car_capacity;
    document.getElementById("cap-mc").value = c.mc_capacity;
  } catch (e) { console.error(e); }
}

async function saveCapacity() {
  const payload = {
    car_capacity: parseInt(document.getElementById("cap-car").value, 10) || 0,
    mc_capacity:  parseInt(document.getElementById("cap-mc").value, 10) || 0,
  };
  try {
    const res = await api("/api/parking/capacity", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error("บันทึกไม่สำเร็จ");
    toast("บันทึกจำนวนช่องจอดสำเร็จ", "success");
  } catch (e) {
    toast(e.message, "error");
  }
}

// ---------- Cameras ----------
// การ์ดกล้องทุกใบสร้างจาก "ยี่ห้อที่เลือกอยู่" (deviceCaps) — push URL/คำแนะนำ/ป้าย badge
// จึงเปลี่ยนตามยี่ห้ออัตโนมัติโดยไม่ต้องมีโค้ดแยกต่อยี่ห้อ
async function loadCameras() {
  const list = await api("/api/cameras/config").then(r => r.json());
  const base = pushBaseUrl().replace(/\/$/, "");
  const steps = (deviceCaps.setup_steps || []).map(s => `<li>${s}</li>`).join("");
  const html = list.map(cfg => {
    const pushUrl = deviceCaps.push_url_per_camera
      ? `${base}${deviceCaps.push_url_suffix}${cfg.key}`
      : `${base}${deviceCaps.push_url_suffix}`;
    return `
    <div class="settings-card" id="cam-card-${cfg.key}">
      <div class="cam-card-header">
        <h3>
          ${cfg.name}
          <span class="badge ${cfg.enabled ? 'badge-allow' : 'badge-unknown'}">
            ${cfg.enabled ? '✅ เปิดใช้งาน' : '⛔ ปิดอยู่'}
          </span>
          <span class="badge badge-unknown" id="cam-${cfg.key}-mode-badge">
            ${deviceCaps.label}
          </span>
        </h3>
        <div class="cam-card-actions">
          <button class="btn btn-secondary btn-sm" onclick="testCamera('${cfg.key}')">
            🔌 ทดสอบเชื่อมต่อ
          </button>
        </div>
      </div>
      <div class="form-grid">
        <label>ชื่อกล้อง</label>
        <input id="cam-${cfg.key}-name" type="text" value="${cfg.name}" />
        <label>IP Address *</label>
        <input id="cam-${cfg.key}-ip" type="text" value="${cfg.ip}" placeholder="192.168.1.64" />
        <label>Port</label>
        <input id="cam-${cfg.key}-port" type="number" value="${cfg.port}" />
        <label>Username</label>
        <input id="cam-${cfg.key}-username" type="text" value="${cfg.username}" />
        <label>Password</label>
        <input id="cam-${cfg.key}-password" type="password" value="${cfg.password}" placeholder="(เก็บไว้)" />
        <label>Channel</label>
        <input id="cam-${cfg.key}-channel" type="number" value="${cfg.channel}" min="1" max="4" />
        <label>Barrier Gate No.</label>
        <input id="cam-${cfg.key}-barrier" type="number" value="${cfg.barrier_gate_num}" min="1" max="2" />
        <label>โหมดการตรวจจับ</label>
        <input id="cam-${cfg.key}-mode" type="hidden" value="push" />
        <div style="color:#555; font-size:13px; align-self:center;">📡 ${deviceCaps.protocol} (กล้องส่ง event มาเอง)</div>
        <label>เปิดใช้งานกล้อง</label>
        <label class="switch">
          <input id="cam-${cfg.key}-enabled" type="checkbox" ${cfg.enabled ? 'checked' : ''} />
          <span class="slider"></span>
        </label>
        <label>ยกไม้กั้นอัตโนมัติ (allow list)</label>
        <label class="switch">
          <input id="cam-${cfg.key}-auto" type="checkbox" ${cfg.auto_open_allowed ? 'checked' : ''} />
          <span class="slider"></span>
        </label>
      </div>

      <!-- ภาพสด RTSP — กดปุ่มให้ระบบค้นหา URL อัตโนมัติ (ไม่ต้องรัน CLI) -->
      <div style="margin-top:12px; padding:10px; background:#eef6ff; border:1px dashed #6aa3ff;
                  border-radius:6px; font-size:13px;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
          <b>🎥 ภาพสด (RTSP)</b>
          <button class="btn btn-secondary btn-sm" id="cam-${cfg.key}-rtsp-btn"
                  onclick="probeRtsp('${cfg.key}')">🔍 ค้นหา RTSP อัตโนมัติ</button>
        </div>
        <input id="cam-${cfg.key}-rtsp" type="text" value="${cfg.rtsp_url || ''}"
               placeholder="กดปุ่มค้นหา ระบบจะหา URL ให้ หรือกรอกเอง"
               style="width:100%; box-sizing:border-box; font-family:monospace; font-size:12px;" />
        <div id="cam-${cfg.key}-rtsp-status" style="font-size:12px; color:#555; margin-top:4px;"></div>
        <img id="cam-${cfg.key}-rtsp-preview" alt="ภาพตัวอย่างจากกล้อง"
             style="display:none; max-width:260px; margin-top:8px; border-radius:6px; border:1px solid #ccc;" />
      </div>

      <div class="push-info" id="cam-${cfg.key}-push-info"
           style="margin-top:12px; padding:10px;
                  background:#f5f7fa; border:1px dashed #aaa; border-radius:6px; font-size: 13px;">
        <div style="margin-bottom:6px;"><b>📡 ตั้งค่ากล้อง ${deviceCaps.label} ให้ส่ง event มาที่ server นี้:</b></div>
        <div style="display:flex; gap:6px; align-items:center;">
          <input id="cam-${cfg.key}-push-url" type="text" readonly value="${pushUrl}"
                 style="flex:1; font-family: monospace; font-size: 12px;" />
          <button class="btn btn-secondary btn-sm" onclick="copyPushUrl('${cfg.key}')">📋 Copy</button>
        </div>
        <ul style="margin:8px 0 0 18px; color:#555;">${steps}</ul>
      </div>

      <div style="margin-top: 12px; text-align: right;">
        <button class="btn btn-primary" onclick="saveCamera('${cfg.key}')">💾 บันทึก</button>
      </div>
    </div>
    `;
  }).join("");
  document.getElementById("cameras-list").innerHTML = html;
}

function toggleModeInfo(key) {
  // ทุกยี่ห้อที่รองรับเป็น push ล้วน — push-info แสดงตลอด ไม่มีโหมดให้สลับ
  const info = document.getElementById(`cam-${key}-push-info`);
  if (info) info.style.display = "";
}

// Sync ทะเบียน VIP/Member ที่จ่ายแล้ว ขึ้นไปเก็บในตัวกล้องทุกตัวทันที (ปุ่มด่วน —
// ปกติระบบ sync ให้อัตโนมัติทุก ~15 นาทีอยู่แล้ว ดู app/main.py + app/services/camera_vendor.py)
async function syncTrustListNow() {
  const btn = document.getElementById("trust-list-sync-btn");
  const result = document.getElementById("trust-list-sync-result");
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ กำลัง sync…";
  result.textContent = "";
  try {
    const res = await api("/api/cameras/trust-list/sync", { method: "POST" });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || "sync ไม่สำเร็จ");
    if (d.trust_list_enabled === false) {
      result.textContent = "⚠️ การนำทะเบียนขึ้น IPC ถูกปิดอยู่ — เปิดในหัวข้อ 'ชุดอุปกรณ์' ก่อน";
      toast("ปิดอยู่ — ไม่ได้ sync", "error");
      return;
    }
    // Excelsoo คืน queued_ops (เข้าคิวส่งตอน heartbeat) / Dahua+Hikvision คืน inserted/removed
    const lines = (d.results || []).map(r => {
      if (r.skipped) return `${r.camera_key} (${r.ip}): ⚠️ ต่อกล้องไม่ได้ — ข้ามรอบนี้`;
      if (r.queued_ops !== undefined) {
        return `${r.camera_key} (${r.ip}): คิวคำสั่ง ${r.queued_ops} รายการ (ส่งตอน heartbeat ถัดไป)`;
      }
      return `${r.camera_key} (${r.ip}): +${r.inserted} เพิ่ม, -${r.removed} ถอด, ${r.unchanged} เดิม` +
             (r.errors ? ` ⚠️ ${r.errors} error` : "");
    });
    result.innerHTML = lines.length
      ? lines.map(l => `<div>${l}</div>`).join("")
      : "<div>ไม่มีกล้องที่เปิดใช้งาน</div>";
    toast(`Sync ทะเบียนขึ้นกล้อง (${d.vendor || deviceCaps.vendor}) เสร็จแล้ว ✅`, "success");
  } catch (e) {
    result.textContent = "❌ " + e.message;
    toast("Sync ไม่สำเร็จ: " + e.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

// ค้นหา RTSP URL อัตโนมัติ (server ไล่ลอง path ให้ — ช่างไม่ต้องรัน CLI)
async function probeRtsp(key) {
  const btn = document.getElementById(`cam-${key}-rtsp-btn`);
  const status = document.getElementById(`cam-${key}-rtsp-status`);
  const field = document.getElementById(`cam-${key}-rtsp`);
  const preview = document.getElementById(`cam-${key}-rtsp-preview`);
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ กำลังค้นหา…";
  status.textContent = "กำลังลองหลาย URL กับกล้อง (อาจใช้เวลาสักครู่)…";
  status.style.color = "#555";
  preview.style.display = "none";
  try {
    const res = await api(`/api/cameras/config/${key}/probe-rtsp`, { method: "POST" });
    const d = await res.json();
    if (d.ok) {
      field.value = d.url;
      status.textContent = `✅ เจอแล้ว ${d.width}×${d.height} — บันทึกให้อัตโนมัติแล้ว`;
      status.style.color = "var(--ok, #16a34a)";
      if (d.preview_path) {
        preview.src = d.preview_path + "?t=" + Date.now();
        preview.style.display = "block";
      }
      toast("เจอ RTSP แล้ว ✅", "success");
    } else {
      status.textContent = "❌ " + (d.reason || "ไม่เจอ RTSP");
      status.style.color = "#c0392b";
      toast(d.reason || "ไม่เจอ RTSP", "error");
    }
  } catch (e) {
    status.textContent = "❌ " + e.message;
    status.style.color = "#c0392b";
    toast("ค้นหาล้มเหลว: " + e.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

function copyPushUrl(key) {
  const el = document.getElementById(`cam-${key}-push-url`);
  el.select();
  navigator.clipboard.writeText(el.value).then(
    () => toast("คัดลอก URL แล้ว", "success"),
    () => toast("คัดลอกไม่ได้ ลอง copy เอง", "error"),
  );
}

async function saveCamera(key) {
  const v = (suffix) => document.getElementById(`cam-${key}-${suffix}`).value;
  const c = (suffix) => document.getElementById(`cam-${key}-${suffix}`).checked;
  const payload = {
    name: v("name"),
    ip: v("ip"),
    port: parseInt(v("port"), 10) || 80,
    username: v("username"),
    password: v("password"),
    model: deviceCaps.model || "",
    rtsp_url: v("rtsp") || null,
    channel: parseInt(v("channel"), 10) || 1,
    barrier_gate_num: parseInt(v("barrier"), 10) || 1,
    enabled: c("enabled"),
    auto_open_allowed: c("auto"),
    detection_mode: v("mode") || "push",
  };
  if (!payload.ip) { toast("กรุณากรอก IP", "error"); return; }
  if (!payload.password) { toast("กรุณากรอกรหัสผ่าน", "error"); return; }

  try {
    const res = await api(`/api/cameras/config/${key}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "บันทึกไม่สำเร็จ");
    }
    toast("บันทึกสำเร็จ — ระบบ restart listener ให้แล้ว", "success");
    loadCameras();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function testCamera(key) {
  toast("กำลังทดสอบ...", "info");
  try {
    const res = await api(`/api/cameras/config/${key}/test`, { method: "POST" });
    const data = await res.json();
    toast(data.reason || (data.ok
      ? `✅ เชื่อมต่อกล้อง ${data.ip}:${data.port} สำเร็จ`
      : `❌ เชื่อมต่อกล้อง ${data.ip}:${data.port} ไม่ได้`),
      data.ok ? "success" : "error");
  } catch (e) {
    toast("ทดสอบไม่ได้: " + e.message, "error");
  }
}

// ---------- Change password ----------
async function changePassword() {
  const oldp = document.getElementById("cp-old").value;
  const newp = document.getElementById("cp-new").value;
  const conf = document.getElementById("cp-confirm").value;
  if (!oldp || !newp) { toast("กรอกรหัสผ่านให้ครบ", "error"); return; }
  if (newp.length < 6) { toast("รหัสใหม่อย่างน้อย 6 ตัวอักษร", "error"); return; }
  if (newp !== conf) { toast("รหัสใหม่ไม่ตรงกัน", "error"); return; }

  try {
    const res = await api("/api/auth/change-password", {
      method: "POST",
      body: JSON.stringify({ old_password: oldp, new_password: newp }),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "เปลี่ยนรหัสไม่สำเร็จ");
    }
    toast("เปลี่ยนรหัสผ่านสำเร็จ", "success");
    document.getElementById("cp-old").value = "";
    document.getElementById("cp-new").value = "";
    document.getElementById("cp-confirm").value = "";
  } catch (e) {
    toast(e.message, "error");
  }
}

// ---------- Users list ----------
async function loadUsers() {
  try {
    const users = await api("/api/auth/users").then(r => r.json());
    document.getElementById("users-section").style.display = "block";
    document.getElementById("users-body").innerHTML = users.map(u => {
      const created = new Date(u.created_at).toLocaleString("th-TH");
      const last = u.last_login ? new Date(u.last_login).toLocaleString("th-TH") : "—";
      return `<tr>
        <td>${u.id}</td>
        <td><b>${u.username}</b></td>
        <td>${u.full_name || "—"}</td>
        <td><span class="badge badge-${u.role === 'admin' ? 'allow' : 'unknown'}">${u.role}</span></td>
        <td>${u.is_active ? '✅' : '⛔'}</td>
        <td>${created}</td>
        <td>${last}</td>
      </tr>`;
    }).join("");
  } catch (e) { /* not admin */ }
}

bootstrap();
