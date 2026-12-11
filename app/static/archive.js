// Standalone admin component; works on Settings and the main admin session.
(() => {
  let busy = false;
  const host = document.getElementById('archive-panel');
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  async function request(path, method = 'GET', body) {
    const res = await fetch('/api/admin/archive' + path, {
      method, headers: {Authorization: 'Bearer ' + localStorage.getItem('token'), 'Content-Type': 'application/json'},
      body: body ? JSON.stringify(body) : undefined
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'HTTP ' + res.status);
    return data;
  }
  function message(text) {
    const el = document.getElementById('archive-message');
    if (el) el.textContent = text;
  }
  const states = {preparing:'กำลังสำรอง',ready:'สำรองพร้อมแล้ว รอยืนยันลบ',cleaning:'กำลังลบ / สามารถลองต่อได้',partial:'ลบได้บางส่วน กรุณาลองต่อ',completed:'เสร็จแล้ว',failed:'สำรองไม่สำเร็จ'};
  async function refresh() {
    const data = await request('/status');
    if (host && !busy) {
      document.getElementById('archive-enabled').checked = data.enabled;
      document.getElementById('archive-months').value = data.months;
      document.getElementById('archive-status').textContent = `รายการที่พร้อม Archive ${data.eligible_events.toLocaleString()} รายการ | เก่ากว่า ${data.cutoff_local} (เวลาเครื่อง Server)\nไฟล์สำรอง: ${data.archive_folder}`;
      const history = await request('/history');
      document.getElementById('archive-history').innerHTML = history.items.map(item => `<div style="border-top:1px solid #8885;padding:12px 0">
        <b>${escape(item.created_at)} UTC — ${escape(states[item.state] || item.state)}</b><br>
        ${item.events || 0} รายการ · Snapshot ${item.snapshot_files || 0} ไฟล์ · ไฟล์เดิมหาย/ข้าม ${item.missing_files || 0}<br>
        ลบแล้ว ${item.deleted_events || 0} รายการ / ${item.deleted_snapshots || 0} รูป
        ${item.error ? `<p>${escape(item.error)}</p>` : ''}
        ${(item.errors || []).length ? `<p>${escape(item.errors.slice(0, 5).join('\n'))}</p>` : ''}
        <div>${Object.keys(item.files || {}).concat(item.files ? ['manifest.json'] : []).map(name => `<button class="btn" data-job="${escape(item.id)}" data-download="${escape(name)}">ดาวน์โหลด ${escape(name)}</button>`).join(' ')}</div>
        ${['ready','cleaning','partial'].includes(item.state) ? `<button class="btn btn-danger" data-cleanup="${escape(item.id)}">ยืนยันลบชุดนี้ / ลองต่อ</button>` : ''}
        </div>`).join('') || 'ยังไม่มีประวัติ';
    }
    const muted = Number(localStorage.getItem('archive-reminder-until') || 0);
    if (data.due && !busy && Date.now() > muted && !document.getElementById('archive-reminder')) {
      const dialog = document.createElement('dialog');
      dialog.id = 'archive-reminder';
      dialog.style.cssText = 'max-width:520px;padding:24px;border-radius:12px;border:1px solid #888';
      dialog.innerHTML = `<h2>ถึงเวลาเก็บ Archive</h2><p>พบประวัติเก่ากว่า ${data.months} เดือน จำนวน ${data.eligible_events.toLocaleString()} รายการ</p><p>สำรอง Excel ฐานข้อมูล และ Snapshot ก่อนยืนยันลบ ขณะนี้ยังไม่มีการลบอัตโนมัติ</p><button class="btn btn-primary" id="archive-open">เปิดจัดการ Archive</button> <button class="btn" id="archive-later">เตือนอีกครั้งพรุ่งนี้</button>`;
      document.body.appendChild(dialog);
      const close = () => { localStorage.setItem('archive-reminder-until', String(Date.now() + 86400000)); dialog.close(); dialog.remove(); };
      dialog.querySelector('#archive-later').onclick = close;
      dialog.querySelector('#archive-open').onclick = () => { close(); location.href = '/settings#archive-panel'; };
      dialog.addEventListener('cancel', e => { e.preventDefault(); close(); });
      dialog.showModal();
    }
  }
  async function action(fn) {
    if (busy) return;
    busy = true;
    if (host) host.querySelectorAll('button').forEach(b => b.disabled = true);
    try { await fn(); } catch (e) { message(e.message); }
    finally { busy = false; if (host) host.querySelectorAll('button').forEach(b => b.disabled = false); await refresh().catch(e => message(e.message)); }
  }
  async function boot() {
    if (!localStorage.getItem('token')) return;
    const me = await fetch('/api/auth/me', {headers: {Authorization:'Bearer ' + localStorage.getItem('token')}});
    if (!me.ok || (await me.json()).role !== 'admin') return;
    if (host) {
      host.hidden = false;
      host.innerHTML = `<h2>Archive ประวัติและ Snapshot</h2><div class="settings-card">
        <p>เก็บสมาชิก บิล รายรับ กะ และเหตุการณ์ที่ใช้คำนวณการจอดไว้ ลบเฉพาะประวัติเก่าที่ไม่เกี่ยวข้องกับรายการเหล่านี้<br>รูปที่ผูกกับบิลและรูปกำพร้าที่ไม่มีประวัติอ้างอิงยังไม่ถูกลบในรุ่นนี้</p>
        <label><input id="archive-enabled" type="checkbox"> เปิดแจ้งเตือนเมื่อมีข้อมูลเกินอายุ</label>
        <p>เก็บย้อนหลัง <input id="archive-months" type="number" min="1" max="120" value="6" style="width:80px"> เดือน
        <button class="btn" data-months="3">3 เดือน</button> <button class="btn" data-months="6">6 เดือน</button>
        <button class="btn btn-primary" id="archive-save">บันทึก</button></p>
        <p id="archive-status" style="white-space:pre-wrap"></p>
        <p>1. สร้างสำรอง → 2. ดาวน์โหลดไปเก็บอีกไดรฟ์ → 3. ยืนยันลบชุดที่สำรองแล้ว<br>ไฟล์สำรองมีรูปภาพด้วย การเก็บสำรองไว้ไดรฟ์เดิมยังใช้พื้นที่อยู่ ฐานข้อมูลจะนำพื้นที่ว่างกลับมาใช้โดยขนาดไฟล์อาจไม่ลดทันที</p>
        <button class="btn btn-primary" id="archive-prepare">สร้างชุดสำรอง Excel + DB + Snapshot</button>
        <p id="archive-message" role="status" style="white-space:pre-wrap"></p><div id="archive-history"></div></div>`;
      host.addEventListener('click', e => {
        const b = e.target.closest('button');
        if (!b || busy) return;
        if (b.dataset.months) document.getElementById('archive-months').value = b.dataset.months;
        if (b.id === 'archive-save') action(async () => {
          await request('/settings','PUT',{enabled:document.getElementById('archive-enabled').checked,months:Number(document.getElementById('archive-months').value)});
          message('บันทึกแล้ว');
        });
        if (b.id === 'archive-prepare') action(async () => {
          message('กำลังสำรองและตรวจสอบไฟล์ อาจใช้เวลาหลายนาที กรุณารอ หากการเชื่อมต่อขาดให้ตรวจประวัติก่อนสร้างซ้ำ');
          const result = await request('/prepare','POST');
          message(`สำรองผ่านการตรวจสอบ ${result.events} รายการแล้ว ดาวน์โหลดไฟล์และยืนยันลบชุดนี้ได้`);
        });
        if (b.dataset.cleanup) {
          const confirmation = prompt('ลบประวัติและ Snapshot ของชุดนี้ที่ยังเข้าเงื่อนไข โดยเก็บไฟล์สำรองไว้\nพิมพ์ ARCHIVE เพื่อยืนยัน');
          if (confirmation === 'ARCHIVE') action(async () => {
            message('กำลังตรวจไฟล์สำรองซ้ำและลบข้อมูลชุดที่ยืนยัน...');
            const result = await request('/' + b.dataset.cleanup + '/cleanup','POST',{confirmation});
            message(`${states[result.state]}: ลบ ${result.deleted_events} รายการ / ${result.deleted_snapshots} รูป`);
          });
        }
        if (b.dataset.download) action(async () => {
          const res = await fetch(`/api/admin/archive/${b.dataset.job}/download/${b.dataset.download}`, {headers:{Authorization:'Bearer ' + localStorage.getItem('token')}});
          if (!res.ok) throw new Error('ดาวน์โหลดไม่สำเร็จ');
          const url = URL.createObjectURL(await res.blob());
          const a = document.createElement('a'); a.href = url; a.download = `archive_${b.dataset.job.slice(0,8)}_${b.dataset.download}`;
          a.click(); setTimeout(() => URL.revokeObjectURL(url), 60000);
        });
      });
    }
    await refresh();
    if (host && location.hash === '#archive-panel') host.scrollIntoView();
    setInterval(() => { if (!busy) refresh().catch(console.error); }, 300000);
  }
  boot().catch(e => { message(e.message); console.error('Archive:', e); });
})();
